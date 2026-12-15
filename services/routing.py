import math

import httpx

from config import required

MATRIX_URL = "https://api.openrouteservice.org/v2/matrix/driving-car"


class RoutingError(Exception):
    pass


def rank_drivers(origins: dict[str, list[float]], pickup: list[float]) -> list[tuple[str, float]]:
    if not origins:
        return []
    count = len(origins)
    # Every pair is [longitude, latitude]. The last location is the only destination.
    payload = {
        "locations": [*origins.values(), pickup],
        "sources": list(range(count)),
        "destinations": [count],
        "metrics": ["duration"],
    }
    try:
        response = httpx.post(MATRIX_URL, json=payload, timeout=12,
                              headers={"Authorization": required("ORS_API_KEY")})
        response.raise_for_status()
        data = response.json()
    except httpx.TimeoutException:
        raise RoutingError("ROUTING_TIMEOUT") from None
    except httpx.HTTPStatusError as exc:
        reason = "ROUTING_QUOTA" if exc.response.status_code == 429 else "ROUTING_UNAVAILABLE"
        raise RoutingError(reason) from None
    except (httpx.HTTPError, ValueError):
        raise RoutingError("ROUTING_UNAVAILABLE") from None

    rows = data.get("durations") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) != count:
        raise RoutingError("ROUTING_UNAVAILABLE")
    ranked = []
    for uid, row in zip(origins, rows):
        if not isinstance(row, list) or len(row) != 1:
            continue
        seconds = row[0]
        if type(seconds) in (int, float) and 0 <= seconds < 2**63 and math.isfinite(seconds):
            ranked.append((uid, seconds))
    return sorted(ranked, key=lambda item: (item[1], item[0]))
