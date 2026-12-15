import math
import time

from fastapi import HTTPException
from firebase_admin import db, firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from services.routing import rank_drivers


def fresh_location(value, now_ms: int) -> bool:
    if not isinstance(value, dict) or value.get("online") is not True:
        return False
    lat, lng, stamp = (value.get(k) for k in ("lat", "lng", "updatedAt"))
    return (type(lat) in (int, float) and -90 <= lat <= 90
            and type(lng) in (int, float) and -180 <= lng <= 180
            and type(stamp) is int and 0 <= now_ms - stamp <= 30_000)


def idle(driver: dict) -> bool:
    vehicle = driver.get("ambulanceId")
    return (driver.get("available") is True and driver.get("activeBookingId", "") is None
            and isinstance(vehicle, str) and bool(vehicle.strip()))


def validate(user, trip, uid, booking_id):
    if user.get("role") != "PATIENT":
        raise HTTPException(403, "PATIENT_REQUIRED")
    if not trip:
        raise HTTPException(404, "BOOKING_NOT_FOUND")
    if trip.get("patientId") != uid:
        raise HTTPException(403, "NOT_OWNER")
    if user.get("activeBookingId") != booking_id:
        raise HTTPException(409, "NOT_ACTIVE")
    if trip.get("status") == "ASSIGNED":
        if not trip.get("driverId") or not trip.get("ambulanceId"):
            raise HTTPException(409, "INVALID_ASSIGNMENT")
        return
    if (trip.get("status") != "SEARCHING" or trip.get("driverId") is not None
            or not isinstance(trip.get("pickup"), firestore.GeoPoint)):
        raise HTTPException(409, "NOT_SEARCHING")


def assigned(trip):
    return {key: trip[key] for key in ("status", "driverId", "ambulanceId", "etaSeconds")}


def dispatch(uid: str, booking_id: str) -> dict:
    store = firestore.client()
    patient = store.collection("users").document(uid)
    booking = store.collection("bookings").document(booking_id)
    drivers = store.collection("drivers")
    user = patient.get().to_dict() or {}
    trip = booking.get().to_dict()
    validate(user, trip, uid, booking_id)
    if trip["status"] == "ASSIGNED":
        return assigned(trip)

    pickup = trip["pickup"]
    locations = db.reference("driverLocations")
    origins = {}
    for doc in drivers.where(filter=FieldFilter("available", "==", True)).stream():
        if not idle(doc.to_dict()):
            continue
        fix = locations.child(doc.id).get()
        if fresh_location(fix, time.time_ns() // 1_000_000):
            origins[doc.id] = [fix["lng"], fix["lat"]]

    # Never repeat the paid/quota-limited matrix call on transaction retries.
    ranked = rank_drivers(origins, [pickup.longitude, pickup.latitude])
    latest = {key: locations.child(key).get() for key, _ in ranked}

    @firestore.transactional
    def reserve(transaction):
        profile = patient.get(transaction=transaction).to_dict() or {}
        current = booking.get(transaction=transaction).to_dict()
        validate(profile, current, uid, booking_id)
        if current["status"] == "ASSIGNED":
            return assigned(current)
        if current["pickup"] != pickup:
            raise HTTPException(409, "PICKUP_CHANGED")

        for driver_id, duration in ranked:
            ref = drivers.document(driver_id)
            driver = ref.get(transaction=transaction).to_dict() or {}
            if not idle(driver) or not fresh_location(latest[driver_id], time.time_ns() // 1_000_000):
                continue
            result = {
                "status": "ASSIGNED", "driverId": driver_id,
                "ambulanceId": driver["ambulanceId"], "etaSeconds": max(1, math.ceil(duration)),
            }
            transaction.update(booking, {
                **result, "assignedAt": firestore.SERVER_TIMESTAMP, "updatedAt": firestore.SERVER_TIMESTAMP
            })
            transaction.update(ref, {"available": False, "activeBookingId": booking_id})
            return result
        return {"status": "NO_AVAILABLE_DRIVER", "bookingStatus": "SEARCHING"}

    return reserve(store.transaction())
