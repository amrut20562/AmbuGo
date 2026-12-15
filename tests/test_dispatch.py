import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient
from firebase_admin import firestore

from main import app
from services.dispatch import fresh_location
from services.routing import MATRIX_URL, rank_drivers


BOOKING = "b" * 20
HEADERS = {"Authorization": "Bearer test-token"}
FIX = {"online": True, "updatedAt": 100_000, "lat": 18, "lng": 72}


class DispatchTests(unittest.TestCase):
    def mock(self, target, **kwargs):
        p = patch(target, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def setUp(self):
        self.api = TestClient(app)
        self.mock("main.firebase_app")
        self.verify = self.mock("main.auth.verify_id_token", return_value={"uid": "patient"})
        self.mock("services.routing.required", return_value="test-only")
        self.http = self.mock("services.routing.httpx.post")
        self.http.return_value.json.return_value = {"durations": [[90.2], [40.5]]}
        self.mock("services.dispatch.time.time_ns", return_value=100_000_000_000)
        self.fixes = {"a": FIX.copy(), "b": dict(FIX, lng=73)}
        root = self.mock("services.dispatch.db.reference").return_value
        root.child.side_effect = lambda key: Mock(get=lambda: self.fixes.get(key))
        self.user = {"role": "PATIENT", "activeBookingId": BOOKING}
        self.trip = {"patientId": "patient", "status": "SEARCHING", "driverId": None,
                     "pickup": firestore.GeoPoint(19, 74)}
        self.drivers = {uid: {"available": True, "activeBookingId": None, "ambulanceId": uid.upper()}
                        for uid in self.fixes}
        tables = {"drivers": self.drivers, "users": {"patient": self.user}, "bookings": {BOOKING: self.trip}}
        self.store = self.mock("services.dispatch.firestore.client").return_value

        def collection(name):
            records = tables[name]
            def document(key):
                ref = Mock(id=key)
                ref.get.side_effect = lambda **kwargs: Mock(to_dict=lambda: records.get(key))
                ref.record = records.get(key)
                return ref
            table = Mock(document=document)
            table.where.return_value.stream.side_effect = lambda: [
                Mock(id=key, to_dict=lambda d=d: d.copy()) for key, d in records.items()
                if d["available"]
            ]
            return table

        self.store.collection.side_effect = collection
        self.mock("services.dispatch.firestore.transactional", side_effect=lambda fn: fn)
        self.tx = self.store.transaction.return_value
        self.tx.update.side_effect = lambda ref, values: ref.record.update(values)

    def send(self, **extra):
        return self.api.post("/dispatch", json={"bookingId": BOOKING, **extra}, headers=HEADERS)

    def test_health_and_auth(self):
        self.assertEqual(self.api.get("/health").json(), {"service": "ambugo-backend", "status": "ok"})
        self.assertEqual(self.api.post("/dispatch", json={"bookingId": BOOKING}).status_code, 401)
        self.assertEqual(self.send(driverId="a").status_code, 422)
        self.verify.side_effect = ValueError("private token")
        response = self.send()
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("private token", response.text)
        self.store.collection.assert_not_called()

    def test_denied_before_routing(self):
        for record, key, value, code in [
            (self.user, "role", "DRIVER", 403), (self.trip, "patientId", "other", 403),
            (self.user, "activeBookingId", None, 409), (self.trip, "status", "BAD", 409),
        ]:
            with patch.dict(record, {key: value}):
                self.assertEqual(self.send().status_code, code)
        self.trip.clear()
        self.assertEqual(self.send().status_code, 404)
        self.http.assert_not_called()

    def test_matrix_request_reservation_and_replay(self):
        first = self.send()
        self.assertEqual(first.json(), {"status": "ASSIGNED", "driverId": "b",
                                        "ambulanceId": "B", "etaSeconds": 41})
        self.assertEqual(self.send().json(), first.json())
        self.http.assert_called_once_with(MATRIX_URL, headers={"Authorization": "test-only"},
            json={"locations": [[72, 18], [73, 18], [74, 19]], "sources": [0, 1],
                  "destinations": [2], "metrics": ["duration"]}, timeout=12)
        self.assertEqual(self.tx.update.call_count, 2)
        self.assertIn("assignedAt", self.trip)
        self.assertIn("updatedAt", self.trip)
        self.assertEqual(self.user["activeBookingId"], BOOKING)
        self.assertTrue(self.drivers["a"]["available"])
        self.assertFalse(self.drivers["b"]["available"])
        self.assertEqual(self.drivers["b"]["activeBookingId"], BOOKING)

    def test_freshness_and_coordinates(self):
        self.assertTrue(fresh_location(FIX, 130_000))
        self.assertFalse(fresh_location(FIX, 130_001))
        for override in [{"online": False}, {"lat": True}, {"lng": "1"}, {"lat": 91},
                         {"updatedAt": 100_001}, {"lng": float("nan")}]:
            self.assertFalse(fresh_location({**FIX, **override}, 100_000))

    def test_offline_stale_then_retry(self):
        self.fixes["a"]["online"] = False
        self.fixes["b"]["updatedAt"] = 1
        self.assertEqual(self.send().json()["status"], "NO_AVAILABLE_DRIVER")
        self.http.assert_not_called()
        self.tx.update.assert_not_called()
        self.fixes["a"]["online"] = True
        self.http.return_value.json.return_value = {"durations": [[70]]}
        self.assertEqual(self.send().json()["driverId"], "a")

    def test_busy_and_unlinked_drivers(self):
        self.drivers["a"]["activeBookingId"] = "other"
        self.drivers["b"]["ambulanceId"] = ""
        self.assertEqual(self.send().json()["status"], "NO_AVAILABLE_DRIVER")
        self.http.assert_not_called()

    def test_ties_and_invalid_routes(self):
        self.http.return_value.json.return_value = {"durations": [[2], [2]]}
        self.assertEqual(rank_drivers({"b": [1, 2], "a": [3, 4]}, [5, 6]), [("a", 2), ("b", 2)])
        self.http.return_value.json.return_value = {"durations": [[None], [-1]]}
        self.assertEqual(self.send().json()["status"], "NO_AVAILABLE_DRIVER")
        self.tx.update.assert_not_called()

    def test_race_fallback(self):
        def claim(**kwargs):
            self.drivers["b"]["activeBookingId"] = "other"
            return self.http.return_value
        self.http.side_effect = lambda *args, **kwargs: claim()
        self.assertEqual(self.send().json()["driverId"], "a")
        self.assertEqual(self.drivers["b"]["activeBookingId"], "other")
        self.http.assert_called_once()

    def test_final_validation(self):
        self.http.side_effect = lambda *args, **kwargs: self.user.update(activeBookingId=None) or self.http.return_value
        self.assertEqual(self.send().status_code, 409)
        self.tx.update.assert_not_called()

    def test_timeout_and_quota(self):
        self.http.side_effect = httpx.ReadTimeout("timeout")
        self.assertEqual(self.send().status_code, 504)
        self.http.side_effect = None
        self.http.return_value = httpx.Response(429, request=httpx.Request("POST", MATRIX_URL))
        self.assertEqual(self.send().status_code, 429)
        self.assertEqual(self.trip["status"], "SEARCHING")
        self.tx.update.assert_not_called()
