"""Cryptographic confirmation snapshot hashing and invalidation helpers."""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.database.models import Confirmation, utc_now


def money(value: Decimal | int | str) -> Decimal:
    """Quantize a monetary value strictly to 2 decimal places using Decimal."""
    return Decimal(str(value)).quantize(Decimal("0.01"))


def ensure_utc(dt: datetime) -> datetime:
    """Normalize naive datetimes (e.g. from SQLite) to UTC-aware datetimes."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def generate_confirmation_token() -> str:
    """Generate a cryptographically random URL-safe confirmation token (192 bits)."""
    return secrets.token_urlsafe(24)


def compute_cart_snapshot_hash(
    *,
    restaurant_id: str,
    items: list[tuple[str, int, Decimal]],
    subtotal: Decimal,
    delivery_fee: Decimal,
    total: Decimal,
    delivery_address: str,
    delivery_city: str,
) -> str:
    """Compute canonical SHA-256 hash binding confirmation to exact cart state and total."""
    canonical = {
        "restaurant_id": restaurant_id,
        "items": [
            {
                "dish_id": dish_id,
                "quantity": qty,
                "unit_price": str(money(unit_price)),
            }
            for dish_id, qty, unit_price in sorted(items, key=lambda row: row[0])
        ],
        "subtotal": str(money(subtotal)),
        "delivery_fee": str(money(delivery_fee)),
        "total": str(money(total)),
        "delivery_address": delivery_address,
        "delivery_city": delivery_city,
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def invalidate_user_confirmations(
    session: Session,
    user_id: uuid.UUID,
    *,
    cart_id: uuid.UUID | None = None,
) -> int:
    """Invalidate all unconsumed, active confirmations for a user (optionally one cart)."""
    stmt = (
        update(Confirmation)
        .where(
            Confirmation.user_id == user_id,
            Confirmation.consumed_at.is_(None),
            Confirmation.invalidated_at.is_(None),
        )
        .values(invalidated_at=utc_now())
    )
    if cart_id is not None:
        stmt = stmt.where(Confirmation.cart_id == cart_id)
    result = session.execute(stmt)
    return int(result.rowcount or 0)
