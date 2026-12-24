"""Idempotent seeding for Phase 7 demo delivery partners and operator accounts.

Passwords are NEVER hardcoded. Supply explicit environment variables:
- DEMO_OPERATOR_R001_PASSWORD
- DEMO_OPERATOR_R002_PASSWORD
- DEMO_DELIVERY_OPERATOR_PASSWORD
In development/test only, pass ``--dev-random`` to generate ephemeral random passwords.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import secrets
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

# SHA-256 digests of retired default demo passwords (literals intentionally removed).
_RETIRED_PASSWORD_HASHES = frozenset(
    {
        "b9c97969e5082e4d3ef6a6a8c67e5f6e86fdcfca9cb8272b7556b4d2553a1d73",
        "d24ea05525096c1f2159a29368186df29172cc9bc183ff8b8a7d079f565772e5",
        "d54df140b4ff25e363c9e95a3cb0d0e0a7c76d50d4d3ff36243be276645e2e66",
    }
)

DEMO_OPERATORS: tuple[dict[str, str | None], ...] = (
    {
        "email": "operator.r001@twiggy-demo.example.com",
        "password_env": "DEMO_OPERATOR_R001_PASSWORD",
        "full_name": "Kitchen Operator R001 (Demo)",
        "role": "restaurant_operator",
        "restaurant_id": "R001",
        "city": "Bengaluru",
    },
    {
        "email": "operator.r002@twiggy-demo.example.com",
        "password_env": "DEMO_OPERATOR_R002_PASSWORD",
        "full_name": "Kitchen Operator R002 (Demo)",
        "role": "restaurant_operator",
        "restaurant_id": "R002",
        "city": "Mumbai",
    },
    {
        "email": "delivery.ops@twiggy-demo.example.com",
        "password_env": "DEMO_DELIVERY_OPERATOR_PASSWORD",
        "full_name": "Delivery Operations Desk (Demo)",
        "role": "delivery_operator",
        "restaurant_id": None,
        "city": "Bengaluru",
    },
)


def _is_retired_password(plain: str) -> bool:
    return hashlib.sha256(plain.encode("utf-8")).hexdigest() in _RETIRED_PASSWORD_HASHES


def _resolve_operator_password(
    spec: dict[str, str | None],
    *,
    app_env: str,
    dev_random: bool,
    password_overrides: dict[str, str] | None = None,
) -> tuple[str, bool]:
    env_name = str(spec["password_env"])
    email = str(spec["email"])

    if password_overrides and email in password_overrides:
        candidate = password_overrides[email].strip()
    elif password_overrides and env_name in password_overrides:
        candidate = password_overrides[env_name].strip()
    else:
        candidate = os.getenv(env_name, "").strip()

    if candidate:
        if _is_retired_password(candidate):
            raise RuntimeError(
                f"{env_name} uses a retired default demo password. Choose a unique strong password."
            )
        if app_env == "production" and len(candidate) < 12:
            raise RuntimeError(
                f"{env_name} must be at least 12 characters when seeding in production."
            )
        return candidate, False

    if app_env == "production":
        raise RuntimeError(
            f"Refusing to seed demo operator '{email}' in production without explicit {env_name}."
        )
    if not dev_random:
        raise RuntimeError(
            f"Missing {env_name} for demo operator '{email}'. "
            "Set the environment variable or pass --dev-random in development."
        )
    return secrets.token_urlsafe(18), True


def seed_demo_operators(
    session: Session,
    *,
    app_env: str | None = None,
    dev_random: bool = False,
    rotate_existing: bool = False,
    password_overrides: dict[str, str] | None = None,
) -> tuple[int, list[tuple[str, str]]]:
    """Idempotently create (or safely rotate) operator accounts using env or random dev passwords."""
    resolved_env = (app_env or os.getenv("APP_ENV", "development")).strip().lower()
    created_or_existing = 0
    generated_credentials: list[tuple[str, str]] = []

    for spec in DEMO_OPERATORS:
        rid = spec["restaurant_id"]
        if rid is not None and session.get(Restaurant, rid) is None:
            continue
        email = str(spec["email"])
        existing = session.scalar(select(User).where(User.email == email))
        if existing is None:
            password, was_generated = _resolve_operator_password(
                spec,
                app_env=resolved_env,
                dev_random=dev_random,
                password_overrides=password_overrides,
            )
            user = User(
                email=email,
                password_hash=hash_password(password),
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
            if was_generated:
                generated_credentials.append((email, password))
        elif rotate_existing:
            password, was_generated = _resolve_operator_password(
                spec,
                app_env=resolved_env,
                dev_random=dev_random,
                password_overrides=password_overrides,
            )
            existing.password_hash = hash_password(password)
            if was_generated:
                generated_credentials.append((email, password))
        created_or_existing += 1
    session.commit()
    return created_or_existing, generated_credentials


def seed_operations(
    session: Session,
    *,
    reset_partner_status: bool = False,
    app_env: str | None = None,
    dev_random: bool = False,
    password_overrides: dict[str, str] | None = None,
) -> dict[str, int]:
    """Seed both demo delivery partners and demo operator accounts idempotently."""
    partners_total = seed_demo_delivery_partners(session, reset_status=reset_partner_status)
    operators_total, _generated = seed_demo_operators(
        session,
        app_env=app_env,
        dev_random=dev_random,
        password_overrides=password_overrides,
    )
    return {"delivery_partners": partners_total, "demo_operators": operators_total}


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Phase 7 demo partners and operators.")
    parser.add_argument(
        "--reset-partners",
        action="store_true",
        help="Reset seeded demo delivery partners back to AVAILABLE at initial coordinates.",
    )
    parser.add_argument(
        "--dev-random",
        action="store_true",
        help="Generate ephemeral random passwords in non-production when env vars are unset.",
    )
    parser.add_argument(
        "--rotate-existing",
        action="store_true",
        help="Safely rotate passwords on existing operator accounts without deleting history.",
    )
    args = parser.parse_args()

    resolved_env = os.getenv("APP_ENV", "development").strip().lower()
    if resolved_env == "production" and args.dev_random:
        raise SystemExit("Refusing --dev-random in production. Supply explicit env passwords.")

    session_factory = get_session_factory()
    with session_factory() as session:
        partners_total = seed_demo_delivery_partners(session, reset_status=args.reset_partners)
        operators_total, generated = seed_demo_operators(
            session,
            app_env=resolved_env,
            dev_random=args.dev_random,
            rotate_existing=args.rotate_existing,
        )

    print("=== TWIGGY GENIE OPERATIONS SEED REPORT ===")
    print(f"Demo delivery partners in DB: {partners_total}")
    print(f"Demo operator accounts ready: {operators_total}")
    if generated:
        print("Generated one-time dev operator credentials (store securely; not saved in code):")
        for email, password in generated:
            print(f"  {email}: {password}")


if __name__ == "__main__":
    main()
