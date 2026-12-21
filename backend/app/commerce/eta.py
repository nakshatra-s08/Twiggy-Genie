"""Deterministic Haversine distance and delivery ETA calculations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal

from app.config import CITY_CENTRES, Settings
from app.database.models import Restaurant, UserProfile

EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class DeliveryEstimate:
    """Computed delivery coordinate snapshot, distance, and approximate ETA."""

    distance_km: Decimal
    travel_minutes: int
    eta_minutes: int
    is_approximate: bool
    delivery_latitude: float
    delivery_longitude: float
    delivery_city: str
    delivery_address: str


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Return great-circle distance in kilometers between two WGS84 points."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def resolve_user_coordinates(
    profile: UserProfile | None, fallback_city: str | None = None
) -> tuple[float, float, bool, str, str] | None:
    """Resolve delivery coordinates with documented city-centre fallback.

    Returns (lat, lng, is_approximate, city, address) or None if no coordinates
    and no recognized city fallback exist.
    """
    if profile is not None and profile.latitude is not None and profile.longitude is not None:
        city = profile.city
        address = profile.address or f"Delivery address in {city}"
        return (profile.latitude, profile.longitude, False, city, address)

    city_candidate = (fallback_city or (profile.city if profile is not None else "")).strip()
    if city_candidate:
        centre = CITY_CENTRES.get(city_candidate.lower())
        if centre is not None:
            address = (
                profile.address
                if (profile is not None and profile.address)
                else f"Approximate city-centre fallback ({city_candidate})"
            )
            return (centre[0], centre[1], True, city_candidate, address)

    return None


def estimate_delivery(
    *,
    restaurant: Restaurant,
    prep_minutes: int,
    settings: Settings,
    profile: UserProfile | None = None,
    fallback_city: str | None = None,
) -> DeliveryEstimate | None:
    """Calculate ETA = prep_minutes + ceil(distance_km / assumed_speed_kmh * 60).

    Marks estimates as approximate when city-centre fallback coordinates are used
    or always treats travel time as an estimate rather than a guarantee.
    """
    resolved = resolve_user_coordinates(profile, fallback_city or restaurant.city)
    if resolved is None:
        return None

    user_lat, user_lng, used_fallback, city, address = resolved
    raw_dist = haversine_km(restaurant.latitude, restaurant.longitude, user_lat, user_lng)
    distance_km = Decimal(str(raw_dist)).quantize(Decimal("0.01"))
    travel_minutes = max(1, math.ceil((raw_dist / settings.assumed_delivery_speed_kmh) * 60.0))
    eta_minutes = int(prep_minutes) + travel_minutes

    return DeliveryEstimate(
        distance_km=distance_km,
        travel_minutes=travel_minutes,
        eta_minutes=eta_minutes,
        is_approximate=True if used_fallback else False,
        delivery_latitude=user_lat,
        delivery_longitude=user_lng,
        delivery_city=city,
        delivery_address=address,
    )
