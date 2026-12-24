"""Idempotent seeding for Phase 7 demo delivery partners and demo operator accounts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.auth.security import hash_password  # noqa: E402
from app.database.connection import get_session_factory  # noqa: E402
from app.database.models import Restaurant, User, UserProfile  # noqa: E402
from app.delivery.simulator import seed_demo_delivery_partners  # noqa: E402

# Clearly synthetic LOCAL/DEMO credentials (never real secrets or real emails).
DEMO_OPERATORS: tuple[dict[str, str | None], ...] = (
    {
        "email": "operator.r001@twiggy-demo.example.com",
        "password": "DemoOp!R001",
        "full_name": "Kitchen Operator R001 (Demo)",
        "role": "restaurant_operator",
        "restaurant_id": "R001",
        "city": "Bengaluru",
    },
    {
        "email": "operator.r002@twiggy-demo.example.com",
        "password": "DemoOp!R002",
        "full_name": "Kitchen Operator R002 (Demo)",
        "role": "restaurant_operator",
        "restaurant_id": "R002",
        "city": "Mumbai",
    },
    {
        "email": "delivery.ops@twiggy-demo.example.com",
        "password": "DemoDelivery!2026",
        "full_name": "Delivery Operations Desk (Demo)",
        "role": "delivery_operator",
        "restaurant_id": None,
        "city": "Bengaluru",
    },
)


def seed_demo_operators(session: Session) -> int:
    """Idempotently create the seeded demo restaurant and delivery operator accounts."""
    created_or_existing = 0
    for spec in DEMO_OPERATORS:
        rid = spec["restaurant_id"]
        if rid is not None and session.get(Restaurant, rid) is None:
            continue
        existing = session.scalar(select(User).where(User.email == spec["email"]))
        if existing is None:
            user = User(
                email=str(spec["email"]),
                password_hash=hash_password(str(spec["password"])),
                full_name=str(spec["full_name"]),
                role=str(spec["role"]),
                restaurant_id=rid,
                is_active=True,
                is_eval=False,
            )
            profile = UserProfile(
                user=user,
                diet="veg",
                allergens=[],
                city=str(spec["city"]),
            )
            session.add(user)
            session.add(profile)
            session.flush()
        created_or_existing += 1
    session.commit()
    return created_or_existing


def seed_operations(session: Session, *, reset_partner_status: bool = False) -> dict[str, int]:
    """Seed both demo delivery partners and demo operator accounts idempotently."""
    partners_total = seed_demo_delivery_partners(session, reset_status=reset_partner_status)
    operators_total = seed_demo_operators(session)
    return {"delivery_partners": partners_total, "demo_operators": operators_total}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Phase 7 demo partners and operators.")
    parser.add_argument(
        "--reset-partners",
        action="store_true",
        help="Reset seeded demo delivery partners back to AVAILABLE at initial coordinates.",
    )
    args = parser.parse_args()

    session_factory = get_session_factory()
    with session_factory() as session:
        result = seed_operations(session, reset_partner_status=args.reset_partners)

    print("=== TWIGGY GENIE OPERATIONS SEED REPORT ===")
    print(f"Demo delivery partners in DB: {result['delivery_partners']}")
    print(f"Demo operator accounts ready: {result['demo_operators']}")


if __name__ == "__main__":
    main()
