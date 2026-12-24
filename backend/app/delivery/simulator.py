"""Deterministic demo delivery partner pool, simulated route movement, and dynamic ETA."""

from __future__ import annotations

import math
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commerce.eta import haversine_km
from app.delivery.models import DeliveryPartner

# Deterministic demo pool: 12 synthetic delivery partners (2 per supported city).
# No real individuals or third-party delivery companies are represented.
SEED_DELIVERY_PARTNERS: tuple[dict[str, object], ...] = (
    # Bengaluru (around R001–R020 cluster ~12.968, 77.587)
    {
        "id": "DP001",
        "name": "Aarav Rao (Demo)",
        "phone": "+91-90000-00001",
        "vehicle_type": "ev_bike",
        "city": "Bengaluru",
        "current_latitude": 12.9716,
        "current_longitude": 77.5946,
    },
    {
        "id": "DP002",
        "name": "Diya Nair (Demo)",
        "phone": "+91-90000-00002",
        "vehicle_type": "scooter",
        "city": "Bengaluru",
        "current_latitude": 12.9520,
        "current_longitude": 77.5750,
    },
    # Mumbai (~19.059, 72.878)
    {
        "id": "DP003",
        "name": "Kabir Mehta (Demo)",
        "phone": "+91-90000-00003",
        "vehicle_type": "scooter",
        "city": "Mumbai",
        "current_latitude": 19.0620,
        "current_longitude": 72.8750,
    },
    {
        "id": "DP004",
        "name": "Meera Joshi (Demo)",
        "phone": "+91-90000-00004",
        "vehicle_type": "bicycle",
        "city": "Mumbai",
        "current_latitude": 19.0760,
        "current_longitude": 72.8850,
    },
    # Delhi (~28.622, 77.214)
    {
        "id": "DP005",
        "name": "Rohan Verma (Demo)",
        "phone": "+91-90000-00005",
        "vehicle_type": "motorcycle",
        "city": "Delhi",
        "current_latitude": 28.6260,
        "current_longitude": 77.2190,
    },
    {
        "id": "DP006",
        "name": "Ananya Kapoor (Demo)",
        "phone": "+91-90000-00006",
        "vehicle_type": "ev_bike",
        "city": "Delhi",
        "current_latitude": 28.6110,
        "current_longitude": 77.2090,
    },
    # Hyderabad (~17.389, 78.480)
    {
        "id": "DP007",
        "name": "Vikram Reddy (Demo)",
        "phone": "+91-90000-00007",
        "vehicle_type": "scooter",
        "city": "Hyderabad",
        "current_latitude": 17.3920,
        "current_longitude": 78.4840,
    },
    {
        "id": "DP008",
        "name": "Sana Mirza (Demo)",
        "phone": "+91-90000-00008",
        "vehicle_type": "ev_bike",
        "city": "Hyderabad",
        "current_latitude": 17.3790,
        "current_longitude": 78.4710,
    },
    # Chennai (~13.069, 80.275)
    {
        "id": "DP009",
        "name": "Karthik Subramanian (Demo)",
        "phone": "+91-90000-00009",
        "vehicle_type": "motorcycle",
        "city": "Chennai",
        "current_latitude": 13.0710,
        "current_longitude": 80.2770,
    },
    {
        "id": "DP010",
        "name": "Priya Iyer (Demo)",
        "phone": "+91-90000-00010",
        "vehicle_type": "scooter",
        "city": "Chennai",
        "current_latitude": 13.0580,
        "current_longitude": 80.2640,
    },
    # Pune (~18.512, 73.875)
    {
        "id": "DP011",
        "name": "Siddharth Kulkarni (Demo)",
        "phone": "+91-90000-00011",
        "vehicle_type": "ev_bike",
        "city": "Pune",
        "current_latitude": 18.5150,
        "current_longitude": 73.8780,
    },
    {
        "id": "DP012",
        "name": "Ishita Deshmukh (Demo)",
        "phone": "+91-90000-00012",
        "vehicle_type": "bicycle",
        "city": "Pune",
        "current_latitude": 18.5030,
        "current_longitude": 73.8640,
    },
)

TRANSIT_STEP_FRACTION = 0.25
MAX_IN_TRANSIT_FRACTION = 0.90


def seed_demo_delivery_partners(
    session: Session, *, reset_status: bool = False
) -> int:
    """Idempotently upsert the 12 deterministic demo delivery partners."""
    for spec in SEED_DELIVERY_PARTNERS:
        pid = str(spec["id"])
        existing = session.get(DeliveryPartner, pid)
        if existing is None:
            session.add(
                DeliveryPartner(
                    id=pid,
                    name=str(spec["name"]),
                    phone=str(spec["phone"]),
                    vehicle_type=str(spec["vehicle_type"]),
                    city=str(spec["city"]),
                    status="AVAILABLE",
                    current_latitude=float(spec["current_latitude"]),  # type: ignore[arg-type]
                    current_longitude=float(spec["current_longitude"]),  # type: ignore[arg-type]
                    is_demo=True,
                )
            )
        elif reset_status:
            existing.status = "AVAILABLE"
            existing.current_latitude = float(spec["current_latitude"])  # type: ignore[arg-type]
            existing.current_longitude = float(spec["current_longitude"])  # type: ignore[arg-type]
    session.commit()
    return session.query(DeliveryPartner).count()


def interpolate_coordinates(
    lat1: float, lng1: float, lat2: float, lng2: float, fraction: float
) -> tuple[float, float]:
    """Deterministically interpolate between two coordinates, clamped strictly to [0, 1]."""
    t = max(0.0, min(1.0, float(fraction)))
    lat = lat1 + (lat2 - lat1) * t
    lng = lng1 + (lng2 - lng1) * t
    return (round(lat, 6), round(lng, 6))


def build_simulated_route_waypoints(
    pickup_lat: float,
    pickup_lng: float,
    dest_lat: float,
    dest_lng: float,
    steps: int = 10,
) -> list[list[float]]:
    """Generate a deterministic curved simulated polyline between pickup and destination.

    Uses a quadratic Bezier arc with a modest perpendicular offset so the demo route
    looks plausible without claiming real road-network routing.
    """
    n = max(2, int(steps))
    dlat = dest_lat - pickup_lat
    dlng = dest_lng - pickup_lng
    dist_deg = math.hypot(dlat, dlng)
    if dist_deg <= 1e-6:
        return [[round(pickup_lat, 6), round(pickup_lng, 6)], [round(dest_lat, 6), round(dest_lng, 6)]]

    # Deterministic perpendicular offset (~16% of straight-line span) for realistic arc.
    offset = min(0.015, dist_deg * 0.16)
    ctrl_lat = (pickup_lat + dest_lat) / 2.0 + (-dlng / dist_deg) * offset
    ctrl_lng = (pickup_lng + dest_lng) / 2.0 + (dlat / dist_deg) * offset

    waypoints: list[list[float]] = []
    for i in range(n + 1):
        t = i / n
        omt = 1.0 - t
        lat = omt * omt * pickup_lat + 2.0 * omt * t * ctrl_lat + t * t * dest_lat
        lng = omt * omt * pickup_lng + 2.0 * omt * t * ctrl_lng + t * t * dest_lng
        lat = max(-90.0, min(90.0, lat))
        lng = max(-180.0, min(180.0, lng))
        waypoints.append([round(lat, 6), round(lng, 6)])
    waypoints[0] = [round(pickup_lat, 6), round(pickup_lng, 6)]
    waypoints[-1] = [round(dest_lat, 6), round(dest_lng, 6)]
    return waypoints


def midpoint_coordinates(
    lat1: float, lng1: float, lat2: float, lng2: float
) -> tuple[float, float]:
    """Deterministic halfway point helper."""
    return interpolate_coordinates(lat1, lng1, lat2, lng2, 0.5)


def estimate_route_progress(
    pickup_lat: float,
    pickup_lng: float,
    dest_lat: float,
    dest_lng: float,
    current_lat: float,
    current_lng: float,
) -> float:
    """Project current point onto pickup->destination segment, returning fraction in [0, 1]."""
    vx = dest_lat - pickup_lat
    vy = dest_lng - pickup_lng
    denom = vx * vx + vy * vy
    if denom <= 1e-12:
        return 1.0
    wx = current_lat - pickup_lat
    wy = current_lng - pickup_lng
    proj = (wx * vx + wy * vy) / denom
    return max(0.0, min(1.0, proj))


def next_transit_fraction(current_progress: float) -> float:
    """Compute next monotonic IN_TRANSIT fraction (strictly forward, capped below 1.0)."""
    base = max(0.0, min(MAX_IN_TRANSIT_FRACTION, current_progress))
    # Snap with 0.01 tolerance to absorb 6-decimal coordinate rounding (0.25 -> 0.50 -> 0.75 -> 0.90).
    next_step = round((math.floor(base / TRANSIT_STEP_FRACTION + 0.01) + 1) * TRANSIT_STEP_FRACTION, 2)
    if next_step <= base + 1e-4:
        next_step = base + TRANSIT_STEP_FRACTION
    return min(MAX_IN_TRANSIT_FRACTION, round(next_step, 2))


def compute_dynamic_eta(
    *,
    order_status: str,
    delivery_status: str | None,
    pickup_lat: float,
    pickup_lng: float,
    dest_lat: float,
    dest_lng: float,
    partner_lat: float | None,
    partner_lng: float | None,
    base_eta_minutes: int,
    speed_kmh: float,
) -> tuple[int | None, int | None, Decimal | None, str]:
    """Compute honest non-negative simulated ETA range and remaining distance."""
    if order_status == "DELIVERED" or delivery_status == "DELIVERED":
        return (0, 0, Decimal("0.00"), "Delivered")
    if order_status in {"CANCELLED", "REJECTED"} or delivery_status == "CANCELLED":
        return (None, None, None, "Order ended")

    speed = max(1.0, float(speed_kmh))
    route_km = haversine_km(pickup_lat, pickup_lng, dest_lat, dest_lng)

    if delivery_status == "IN_TRANSIT" and partner_lat is not None and partner_lng is not None:
        rem_km = haversine_km(partner_lat, partner_lng, dest_lat, dest_lng)
        travel = max(1, math.ceil((rem_km / speed) * 60.0))
        low = max(1, travel)
        high = low + 4
        return (low, high, Decimal(str(rem_km)).quantize(Decimal("0.01")), f"~{low}–{high} min (simulated)")

    if order_status == "READY_FOR_PICKUP" or delivery_status in {
        "PENDING_ASSIGNMENT",
        "ASSIGNED",
        "PICKED_UP",
    }:
        travel = max(1, math.ceil((route_km / speed) * 60.0))
        low = max(1, travel + 1)
        high = low + 5
        return (low, high, Decimal(str(route_km)).quantize(Decimal("0.01")), f"~{low}–{high} min (simulated)")

    # PLACED / ACCEPTED / PREPARING: base order ETA with realistic prep range.
    safe_base = max(1, int(base_eta_minutes))
    low = max(1, safe_base - 2)
    high = safe_base + 5
    return (low, high, Decimal(str(route_km)).quantize(Decimal("0.01")), f"~{low}–{high} min (simulated)")


def reset_all_demo_partners(session: Session) -> int:
    """Restore every seeded demo partner back to AVAILABLE at their initial coordinates."""
    rows = {r["id"]: r for r in SEED_DELIVERY_PARTNERS}
    partners = list(session.scalars(select(DeliveryPartner)).all())
    for p in partners:
        spec = rows.get(p.id)
        if spec:
            p.status = "AVAILABLE"
            p.current_latitude = float(spec["current_latitude"])  # type: ignore[arg-type]
            p.current_longitude = float(spec["current_longitude"])  # type: ignore[arg-type]
    session.commit()
    return len(partners)
