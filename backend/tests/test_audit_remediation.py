"""Audit remediation tests: H3 operator seeding, L2 prod config, M1 persisted GPS, M3 SSE polling, L1 pagination."""

from __future__ import annotations

import asyncio
import json
import secrets
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.database.models import Dish, Order, Restaurant, User, UserProfile
from app.delivery.models import Delivery, DeliveryPartner
from app.delivery.service import (
    advance_delivery_location,
    build_order_tracking_snapshot,
    complete_delivery,
    update_operator_delivery_location,
)
from app.payments.models import Payment
from scripts.seed_operations import seed_demo_operators, seed_operations


# --- H3: Demo operator password safety ---

def test_seed_operations_refuses_production_without_env_passwords(user_clean_db: Session, monkeypatch) -> None:
    for var in (
        "DEMO_OPERATOR_R001_PASSWORD",
        "DEMO_OPERATOR_R002_PASSWORD",
        "DEMO_DELIVERY_OPERATOR_PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(RuntimeError, match="production"):
        seed_demo_operators(user_clean_db, app_env="production", dev_random=False)


def test_seed_operations_allows_dev_random_and_returns_unique_passwords(user_clean_db: Session, monkeypatch) -> None:
    for var in (
        "DEMO_OPERATOR_R001_PASSWORD",
        "DEMO_OPERATOR_R002_PASSWORD",
        "DEMO_DELIVERY_OPERATOR_PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)
    count, generated = seed_demo_operators(user_clean_db, app_env="development", dev_random=True)
    assert count == 3
    assert len(generated) == 3
    assert len({pw for _, pw in generated}) == 3


def test_seed_operations_rejects_short_prod_password(user_clean_db: Session) -> None:
    with pytest.raises(RuntimeError, match="at least 12 characters"):
        seed_demo_operators(
            user_clean_db,
            app_env="production",
            password_overrides={"DEMO_OPERATOR_R001_PASSWORD": "short"},
        )


# --- L2: Production configuration validation ---

def _base_prod_kwargs() -> dict:
    return {
        "_env_file": None,
        "database_url": "postgresql+psycopg://user:pass@db.example.com/app",
        "jwt_secret_key": secrets.token_urlsafe(32),
        "app_env": "production",
        "cors_origins": "https://app.example.com",
        "razorpay_key_id": "",
        "razorpay_key_secret": "",
        "razorpay_webhook_secret": "",
    }


def test_prod_config_rejects_weak_jwt_secret() -> None:
    kwargs = _base_prod_kwargs()
    kwargs["jwt_secret_key"] = "change-me-please-this-is-a-placeholder-secret-1234"
    s = Settings(**kwargs)
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        s.validate_runtime_security()


def test_prod_config_rejects_wildcard_cors() -> None:
    kwargs = _base_prod_kwargs()
    kwargs["cors_origins"] = "*"
    s = Settings(**kwargs)
    with pytest.raises(ValueError, match="CORS_ORIGINS"):
        s.validate_runtime_security()


def test_prod_config_rejects_unpaired_razorpay_keys() -> None:
    kwargs = _base_prod_kwargs()
    kwargs["razorpay_key_id"] = "rzp_test_only_id"
    kwargs["razorpay_key_secret"] = ""
    s = Settings(**kwargs)
    with pytest.raises(ValueError, match="RAZORPAY_KEY_ID"):
        s.validate_runtime_security()


def test_prod_config_rejects_enabled_eval_without_strong_key() -> None:
    kwargs = _base_prod_kwargs()
    kwargs["eval_token_enabled"] = True
    kwargs["eval_api_key"] = "short"
    s = Settings(**kwargs)
    with pytest.raises(ValueError, match="EVAL_API_KEY"):
        s.validate_runtime_security()


def test_prod_config_accepts_valid_settings() -> None:
    s = Settings(**_base_prod_kwargs())
    s.validate_runtime_security()


# --- M1: Persisted GPS metadata & L1: Pagination ---

def _setup_active_delivery(session: Session) -> tuple[User, Order, Delivery]:
    seed_operations(session, reset_partner_status=True, app_env="test", dev_random=True)
    dish = session.scalar(select(Dish).where(Dish.restaurant_id == "R001"))
    rest = session.get(Restaurant, "R001")
    assert dish is not None and rest is not None
    rest.is_open = True

    cust = User(
        email=f"m1-{uuid.uuid4().hex[:8]}@example.com",
        password_hash="not-used-here",
        full_name="GPS Cust",
        role="customer",
        is_active=True,
    )
    session.add(cust)
    session.flush()
    session.add(
        UserProfile(
            user_id=cust.id,
            diet="veg",
            allergens=[],
            city="Bengaluru",
            address="12 MG Road",
            latitude=12.9716,
            longitude=77.5946,
        )
    )
    from app.database.models import Cart, Confirmation

    cart = Cart(user_id=cust.id, restaurant_id="R001", status="CHECKED_OUT", version=1)
    session.add(cart)
    session.flush()
    conf = Confirmation(
        confirmation_id=uuid.uuid4().hex,
        user_id=cust.id,
        cart_id=cart.id,
        cart_version=1,
        cart_snapshot_hash="b" * 64,
        total_snapshot=Decimal("200.00"),
        requires_high_value_confirm=False,
        expires_at=cust.created_at,
    )
    session.add(conf)
    session.flush()
    order = Order(
        user_id=cust.id,
        restaurant_id="R001",
        cart_id=cart.id,
        confirmation_pk=conf.id,
        status="OUT_FOR_DELIVERY",
        subtotal=Decimal("200.00"),
        delivery_fee=Decimal("0.00"),
        total=Decimal("200.00"),
        eta_minutes=20,
        eta_is_approximate=False,
        distance_km=Decimal("2.00"),
        delivery_address="12 MG Road",
        delivery_city="Bengaluru",
        delivery_latitude=12.9716,
        delivery_longitude=77.5946,
    )
    session.add(order)
    session.flush()
    partner = session.scalar(select(DeliveryPartner).where(DeliveryPartner.city == "Bengaluru"))
    assert partner is not None
    partner.status = "ON_DELIVERY"
    delivery = Delivery(
        order_id=order.id,
        delivery_partner_id=partner.id,
        status="IN_TRANSIT",
        pickup_latitude=rest.latitude,
        pickup_longitude=rest.longitude,
        destination_latitude=12.9716,
        destination_longitude=77.5946,
    )
    session.add(delivery)
    session.commit()
    return cust, order, delivery


def test_gps_metadata_persisted_in_db_and_resets_on_simulation(user_clean_db: Session) -> None:
    settings = get_settings()
    cust, order, delivery = _setup_active_delivery(user_clean_db)

    update_operator_delivery_location(
        user_clean_db,
        delivery.id,
        settings,
        latitude=12.9701,
        longitude=77.5902,
        accuracy_meters=14.5,
        source="gps",
    )

    # Fresh session simulates another worker/process reading strictly from DB.
    FreshSession = sessionmaker(bind=user_clean_db.get_bind(), expire_on_commit=False)
    with FreshSession() as fresh:
        snap = build_order_tracking_snapshot(fresh, order.id, fresh.get(User, cust.id), settings)
        assert snap.is_live_gps is True
        assert snap.location_source == "operator_reported"
        assert snap.location_accuracy_meters == 14.5
        assert snap.tracking_mode_label == "OPERATOR-REPORTED LOCATION (UNATTESTED)"

    # Simulated step resets persisted metadata cleanly back to simulated.
    advance_delivery_location(user_clean_db, delivery.id, settings)
    with FreshSession() as fresh:
        snap2 = build_order_tracking_snapshot(fresh, order.id, fresh.get(User, cust.id), settings)
        assert snap2.is_live_gps is False
        assert snap2.location_accuracy_meters is None
        assert snap2.tracking_mode_label == "SIMULATED DEMO TRACKING"

    complete_delivery(user_clean_db, delivery.id)
    with FreshSession() as fresh:
        snap3 = build_order_tracking_snapshot(fresh, order.id, fresh.get(User, cust.id), settings)
        assert snap3.order_status == "DELIVERED"
        assert snap3.is_live_gps is False


def test_delivery_dashboard_pagination(client: TestClient, user_clean_db: Session) -> None:
    pw_del = secrets.token_urlsafe(16)
    seed_operations(
        user_clean_db,
        reset_partner_status=True,
        app_env="test",
        dev_random=True,
        password_overrides={"DEMO_DELIVERY_OPERATOR_PASSWORD": pw_del},
    )
    login = client.post(
        "/api/auth/login",
        json={"email": "delivery.ops@twiggy-demo.example.com", "password": pw_del},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    page1 = client.get("/api/deliveries?limit=5&offset=0", headers=headers)
    assert page1.status_code == 200
    body1 = page1.json()
    assert len(body1["partners"]) == 5
    assert body1["total_partners"] == 12
    assert body1["limit"] == 5
    assert body1["offset"] == 0
    assert body1["has_more"] is True

    page3 = client.get("/api/deliveries?limit=5&offset=10", headers=headers)
    assert page3.status_code == 200
    body3 = page3.json()
    assert len(body3["partners"]) == 2
    assert body3["has_more"] is False

    # Disallow exceeding max limit=100
    too_big = client.get("/api/deliveries?limit=101", headers=headers)
    assert too_big.status_code == 422

    # /partners pagination
    partners_p = client.get("/api/deliveries/partners?limit=4&offset=4", headers=headers)
    assert partners_p.status_code == 200
    assert len(partners_p.json()) == 4
    # Deterministic non-overlapping ordering
    p1_ids = {p["id"] for p in body1["partners"]}
    p2_ids = {p["id"] for p in partners_p.json()}
    assert len(p1_ids.intersection(p2_ids)) == 1  # offset 4 overlaps index 4


# --- M3: SSE DB-poll fallback detects out-of-band updates ---

def test_sse_db_poll_fallback_picks_up_out_of_band_update(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    from starlette.requests import Request
    from app.api.orders import stream_order_events
    from app.database.connection import get_session_factory

    monkeypatch.setenv("SSE_DB_POLL_SECONDS", "0.1")
    get_settings.cache_clear()
    settings = get_settings()
    cust, order, _delivery = _setup_active_delivery(user_clean_db)
    order_id = order.id

    async def _run() -> list[str]:
        scope = {"type": "http", "method": "GET", "path": f"/api/orders/{order_id}/events", "headers": []}

        async def _receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        request = Request(scope, _receive)
        response = await stream_order_events(
            order_id=order_id,
            request=request,
            current_user=cust,
            db=user_clean_db,
            settings=settings,
        )
        chunks: list[str] = []
        idx = 0
        async for chunk in response.body_iterator:
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else str(chunk)
            chunks.append(text)
            idx += 1
            if idx == 1:
                # Simulate another worker committing directly to DB WITHOUT calling tracking_bus.publish.
                sf = get_session_factory()
                with sf() as other_worker:
                    row = other_worker.get(Order, order_id)
                    assert row is not None
                    row.status = "DELIVERED"
                    other_worker.commit()
            if "event: tracking" in text:
                break
        return chunks

    try:
        frames = asyncio.run(_run())
        assert any("event: snapshot" in f for f in frames)
        tracking_frames = [f for f in frames if "event: tracking" in f]
        assert tracking_frames, f"Expected DB-polled tracking event, got: {frames}"
        data_line = next(line for line in tracking_frames[0].splitlines() if line.startswith("data:"))
        payload = json.loads(data_line[5:].strip())
        assert payload["order_status"] == "DELIVERED"
    finally:
        monkeypatch.setenv("SSE_DB_POLL_SECONDS", "2.0")
        get_settings.cache_clear()
