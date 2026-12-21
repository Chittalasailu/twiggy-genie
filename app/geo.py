"""Distance and delivery ETA. ETA = prep minutes + distance-based travel minutes."""
from __future__ import annotations

import math

from . import config

# Default drop-off point per city (used when a profile has no coordinates).
CITY_CENTERS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

_CITY_ALIASES = {
    "bangalore": "Bengaluru", "bengaluru": "Bengaluru", "blr": "Bengaluru",
    "mumbai": "Mumbai", "bombay": "Mumbai",
    "delhi": "Delhi", "new delhi": "Delhi", "ncr": "Delhi",
    "hyderabad": "Hyderabad", "hyd": "Hyderabad",
    "chennai": "Chennai", "madras": "Chennai",
    "pune": "Pune",
}


def normalize_city(value: str | None) -> str:
    if not value:
        raise ValueError(f"city is required; one of {', '.join(CITY_CENTERS)}")
    key = value.strip().lower()
    if key not in _CITY_ALIASES:
        raise ValueError(f"Twiggy delivers in {', '.join(CITY_CENTERS)} only")
    return _CITY_ALIASES[key]


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def road_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    return haversine_km(lat1, lng1, lat2, lng2) * config.ROAD_FACTOR


def travel_minutes(distance_road_km: float) -> int:
    return max(1, math.ceil(distance_road_km / config.RIDER_SPEED_KMPH * 60))


def eta_minutes(prep_minutes: int, distance_road_km: float) -> int:
    return int(prep_minutes) + travel_minutes(distance_road_km)
