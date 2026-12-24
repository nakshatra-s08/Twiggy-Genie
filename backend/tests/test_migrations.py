"""Migration 0005/0006 upgrade backfill & downgrade safety guard tests (isolated DB)."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

BACKEND_ROOT = Path(__file__).resolve().parent.parent


def _cfg_for(db_url: str) -> Config:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_migration_0006_backfill_and_downgrade_safety_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "mig_test.sqlite3"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", secrets.token_urlsafe(32))
    monkeypatch.setenv("APP_ENV", "test")

    cfg = _cfg_for(db_url)
    # Start at 0005 to seed historical data BEFORE upgrading to 0006.
    command.upgrade(cfg, "0005_phase7_ops_delivery")

    engine = create_engine(db_url)
    try:
        now = datetime.now(UTC).isoformat()
        uid = str(uuid.uuid4())
        eval_uid = str(uuid.uuid4())
        cart_id = str(uuid.uuid4())
        conf_id = str(uuid.uuid4())
        order_id = str(uuid.uuid4())
        pay_id = str(uuid.uuid4())

        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO restaurants (id, name, city, cuisine, description, latitude, longitude, rating, open_hours, is_open, price_band) "
                    "VALUES ('R001', 'Test Rest', 'Bengaluru', 'South Indian', 'desc', 12.97, 77.59, 4.5, '09:00-23:00', 1, 2)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, full_name, role, is_active, is_eval, created_at, updated_at) "
                    "VALUES (:id, 'm@example.com', 'hash', 'Mig User', 'customer', 1, 0, :now, :now)"
                ),
                {"id": uid, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, full_name, role, is_active, is_eval, created_at, updated_at) "
                    "VALUES (:id, 'legacy@eval.local', 'hash', 'Legacy Eval', 'customer', 1, 1, :now, :now)"
                ),
                {"id": eval_uid, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO carts (id, user_id, restaurant_id, status, version, created_at, updated_at) "
                    "VALUES (:id, :uid, 'R001', 'CHECKED_OUT', 1, :now, :now)"
                ),
                {"id": cart_id, "uid": uid, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO confirmations (id, confirmation_id, user_id, cart_id, cart_version, cart_snapshot_hash, total_snapshot, requires_high_value_confirm, expires_at, created_at) "
                    "VALUES (:id, 'tok123', :uid, :cid, 1, 'hash', 200.00, 0, :now, :now)"
                ),
                {"id": conf_id, "uid": uid, "cid": cart_id, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO orders (id, user_id, restaurant_id, cart_id, confirmation_pk, status, subtotal, delivery_fee, total, eta_minutes, eta_is_approximate, distance_km, delivery_address, delivery_city, delivery_latitude, delivery_longitude, status_updated_at, created_at, updated_at) "
                    "VALUES (:id, :uid, 'R001', :cid, :conf, 'CANCELLED', 200.00, 0.00, 200.00, 20, 0, 2.0, 'Addr', 'Bengaluru', 12.97, 77.59, :now, :now, :now)"
                ),
                {"id": order_id, "uid": uid, "cid": cart_id, "conf": conf_id, "now": now},
            )
            conn.execute(
                text(
                    "INSERT INTO payments (id, order_id, user_id, gateway, gateway_order_id, gateway_payment_id, amount, currency, status, signature_verified, created_at, updated_at) "
                    "VALUES (:id, :oid, :uid, 'razorpay', 'order_hist', 'pay_hist', 200.00, 'INR', 'CAPTURED', 1, :now, :now)"
                ),
                {"id": pay_id, "oid": order_id, "uid": uid, "now": now},
            )

        # Upgrade 0005 -> 0006 should backfill PENDING refund + legacy eval_expires_at.
        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert {"refunds", "refund_audit_logs", "rate_limit_events"} <= set(insp.get_table_names())

        with engine.connect() as conn:
            rf_count = conn.execute(text("SELECT COUNT(*) FROM refunds WHERE status = 'PENDING'")).scalar_one()
            assert rf_count == 1
            legacy_exp = conn.execute(
                text("SELECT eval_expires_at FROM users WHERE id = :id"), {"id": eval_uid}
            ).scalar_one()
            assert legacy_exp is not None

        # Downgrade 0006 -> 0005 MUST refuse when refunds rows exist.
        with pytest.raises(RuntimeError, match="refunds financial history exists"):
            command.downgrade(cfg, "0005_phase7_ops_delivery")

        # After archiving/deleting refunds, guard STILL refuses when eval expiry records exist.
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM refund_audit_logs"))
            conn.execute(text("DELETE FROM refunds"))
        with pytest.raises(RuntimeError, match="evaluation expiry records exist"):
            command.downgrade(cfg, "0005_phase7_ops_delivery")

        # Once all guarded records are archived/cleared, downgrade 0006 -> 0005 succeeds.
        with engine.begin() as conn:
            conn.execute(text("UPDATE users SET eval_expires_at = NULL WHERE id = :id"), {"id": eval_uid})
        command.downgrade(cfg, "0005_phase7_ops_delivery")
        assert "refunds" not in set(inspect(engine).get_table_names())

        # Test 0005 -> 0004 guard with READY_FOR_PICKUP.
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE orders SET status = 'READY_FOR_PICKUP' WHERE id = :id"),
                {"id": order_id},
            )
        with pytest.raises(RuntimeError, match="READY_FOR_PICKUP=1"):
            command.downgrade(cfg, "0004_phase6_payments")

        with engine.begin() as conn:
            conn.execute(
                text("UPDATE orders SET status = 'PREPARING' WHERE id = :id"),
                {"id": order_id},
            )
        command.downgrade(cfg, "0004_phase6_payments")
        assert "deliveries" not in set(inspect(engine).get_table_names())

        command.upgrade(cfg, "head")
        assert "refunds" in set(inspect(engine).get_table_names())
    finally:
        engine.dispose()
