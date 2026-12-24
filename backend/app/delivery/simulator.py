"""Deterministic demo delivery partner pool and simulated coordinate helpers."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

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


def seed_demo_delivery_partners(
    session: Session, *, reset_status: bool = False
) -> int:
    """Idempotently upsert the 12 deterministic demo delivery partners."""
    count = 0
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
            count += 1
        elif reset_status:
            existing.status = "AVAILABLE"
            existing.current_latitude = float(spec["current_latitude"])  # type: ignore[arg-type]
            existing.current_longitude = float(spec["current_longitude"])  # type: ignore[arg-type]
            count += 1
    session.commit()
    return session.query(DeliveryPartner).count()


def midpoint_coordinates(
    lat1: float, lng1: float, lat2: float, lng2: float
) -> tuple[float, float]:
    """Deterministic halfway point used when a delivery simulator enters transit."""
    return ((lat1 + lat2) / 2.0, (lng1 + lng2) / 2.0)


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
