"""Phase 10 security & concurrency tests: payment/cancel races, multi-capture, refund recovery,
GPS provenance/freshness/stop, eval atomic quota, trusted proxy, restaurant pagination, prod config.
"""

from __future__ import annotations

import concurrent.futures
import json
import secrets
import threading
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from app.auth.rate_limit import check_db_rate_limit, get_client_ip, reset_all_rate_limiters
from app.auth.security import hash_password
from app.auth.service import cleanup_expired_eval_accounts
from app.commerce.errors import CommerceError
from app.commerce.orders import cancel_order, reject_restaurant_order
from app.config import Settings, get_settings
from app.database.models import Cart, Confirmation, Dish, Order, Restaurant, User, UserProfile, utc_now
from app.delivery.models import Delivery, DeliveryPartner
from app.delivery.service import (
    build_order_tracking_snapshot,
    stop_operator_delivery_location,
    update_operator_delivery_location,
)
from app.payments.models import Payment, Refund, RefundAuditLog
from app.payments.razorpay_client import (
    GatewayOrder,
    GatewayPayment,
    GatewayRefund,
    compute_payment_signature,
    compute_webhook_signature,
)
from app.payments.service import (
    create_payment,
    dispatch_pending_refund,
    initiate_or_retry_refund,
    inr_to_paise,
    process_webhook,
    recover_pending_refunds,
    verify_payment,
)
from scripts.seed_operations import seed_demo_operators, seed_operations


class SmartFakeRazorpay:
    """Deterministic mock supporting order-payment lookup, refund list, and timeout simulation."""

    def __init__(self) -> None:
        self.key_id = "rzp_test_p10"
        self.order_seq = 0
        self.order_payments: dict[str, list[GatewayPayment]] = {}
        self.payments: dict[str, GatewayPayment] = {}
        self.refunds_by_payment: dict[str, list[GatewayRefund]] = {}
        self.create_refund_calls: list[dict[str, object]] = []
        self.timeout_on_create_refund = False
        self.record_refund_even_on_timeout = False

    def create_order(self, *, amount_paise, currency, receipt, notes=None):
        self.order_seq += 1
        oid = f"order_p10_{self.order_seq}_{uuid.uuid4().hex[:6]}"
        return GatewayOrder(id=oid, amount_paise=amount_paise, currency=currency, status="created")

    def fetch_payment(self, payment_id: str):
        return self.payments[payment_id]

    def fetch_order_payments(self, order_id: str):
        return list(self.order_payments.get(order_id, []))

    def create_refund(self, *, payment_id, amount_paise, receipt, notes=None):
        self.create_refund_calls.append(
            {"payment_id": payment_id, "amount_paise": amount_paise, "receipt": receipt}
        )
        rf = GatewayRefund(
            id=f"rfnd_p10_{uuid.uuid4().hex[:8]}",
            payment_id=payment_id,
            amount_paise=amount_paise,
            currency="INR",
            status="pending",
            receipt=receipt,
            notes=notes,
        )
        if self.timeout_on_create_refund:
            if self.record_refund_even_on_timeout:
                self.refunds_by_payment.setdefault(payment_id, []).append(rf)
            raise CommerceError("PAYMENT_GATEWAY_TIMEOUT", "Gateway timed out", status_code=504)
        self.refunds_by_payment.setdefault(payment_id, []).append(rf)
        return rf

    def fetch_refund(self, payment_id: str, refund_id: str):
        for r in self.refunds_by_payment.get(payment_id, []):
            if r.id == refund_id:
                return r
        raise CommerceError("PAYMENT_GATEWAY_ERROR", "Refund not found", status_code=502)

    def fetch_payment_refunds(self, payment_id: str):
        return list(self.refunds_by_payment.get(payment_id, []))


def _rzp_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_p10")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "secret_p10_value_123456")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "whsec_p10_value_123456")
    get_settings.cache_clear()
    return get_settings()


def _mk_order(
    session: Session,
    *,
    status: str = "PLACED",
    total: Decimal = Decimal("250.00"),
    restaurant_id: str = "R001",
    user: User | None = None,
) -> tuple[User, Order]:
    if user is None:
        user = User(
            email=f"p10-{uuid.uuid4().hex[:8]}@example.com",
            password_hash=hash_password("StrongTestPass!123"),
            full_name="Phase10 Tester",
            role="customer",
            is_active=True,
        )
        session.add(user)
        session.flush()
        session.add(
            UserProfile(
                user_id=user.id,
                diet="veg",
                allergens=[],
                city="Bengaluru",
                address="1 MG Road",
                latitude=12.9716,
                longitude=77.5946,
            )
        )
    cart = Cart(user_id=user.id, restaurant_id=restaurant_id, status="CHECKED_OUT", version=1)
    session.add(cart)
    session.flush()
    conf = Confirmation(
        confirmation_id=uuid.uuid4().hex,
        user_id=user.id,
        cart_id=cart.id,
        cart_version=1,
        cart_snapshot_hash="c" * 64,
        total_snapshot=total,
        requires_high_value_confirm=False,
        expires_at=utc_now() + timedelta(minutes=5),
    )
    session.add(conf)
    session.flush()
    order = Order(
        user_id=user.id,
        restaurant_id=restaurant_id,
        cart_id=cart.id,
        confirmation_pk=conf.id,
        status=status,
        subtotal=total,
        delivery_fee=Decimal("0.00"),
        total=total,
        eta_minutes=25,
        eta_is_approximate=False,
        distance_km=Decimal("2.00"),
        delivery_address="1 MG Road",
        delivery_city="Bengaluru",
        delivery_latitude=12.9716,
        delivery_longitude=77.5946,
    )
    session.add(order)
    session.commit()
    return user, order


def _mk_payment(
    session: Session,
    order: Order,
    *,
    status: str = "CREATED",
    verified: bool = False,
    gw_payment_id: str | None = None,
    amount: Decimal | None = None,
) -> Payment:
    p = Payment(
        order_id=order.id,
        user_id=order.user_id,
        gateway="razorpay",
        gateway_order_id=f"order_{uuid.uuid4().hex[:12]}",
        gateway_payment_id=gw_payment_id,
        amount=amount if amount is not None else order.total,
        currency="INR",
        status=status,
        signature_verified=verified,
    )
    session.add(p)
    session.commit()
    return p


def _signed_raw_webhook(secret: str, event_id: str, payload: dict) -> tuple[bytes, str, str]:
    raw = json.dumps(payload).encode("utf-8")
    sig = compute_webhook_signature(raw_body=raw, webhook_secret=secret)
    return raw, sig, event_id


# --- 1. Payment capture vs cancellation / rejection race ---

def test_late_capture_webhook_after_cancel_creates_durable_refund(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _rzp_settings(monkeypatch)
    fake = SmartFakeRazorpay()
    _user, order = _mk_order(user_clean_db, status="CANCELLED")
    payment = _mk_payment(user_clean_db, order, status="PENDING", verified=False)
    gw_pid = f"pay_late_{uuid.uuid4().hex[:8]}"

    raw, sig, eid = _signed_raw_webhook(
        settings.razorpay_webhook_secret or "",
        "evt_late_cap_cancel",
        {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": gw_pid,
                        "order_id": payment.gateway_order_id,
                        "amount": inr_to_paise(payment.amount),
                        "currency": "INR",
                    }
                }
            },
        },
    )
    ack = process_webhook(
        user_clean_db,
        settings,
        raw_body=raw,
        signature_header=sig,
        event_id_header=eid,
        razorpay_client=fake,
    )
    assert ack.status == "processed"
    user_clean_db.refresh(payment)
    assert payment.status == "CAPTURED"
    refund = user_clean_db.scalar(select(Refund).where(Refund.payment_id == payment.id))
    assert refund is not None
    assert refund.initiated_by == "late_capture_after_cancel"
    assert refund.status == "PROCESSING"
    assert len(fake.create_refund_calls) == 1


def test_late_verify_after_restaurant_reject_creates_refund(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _rzp_settings(monkeypatch)
    fake = SmartFakeRazorpay()
    user, order = _mk_order(user_clean_db, status="REJECTED")
    payment = _mk_payment(user_clean_db, order, status="PENDING")
    gw_pid = f"pay_late_rej_{uuid.uuid4().hex[:8]}"
    fake.payments[gw_pid] = GatewayPayment(
        id=gw_pid,
        order_id=payment.gateway_order_id,
        amount_paise=inr_to_paise(payment.amount),
        currency="INR",
        status="captured",
    )
    sig = compute_payment_signature(
        razorpay_order_id=payment.gateway_order_id,
        razorpay_payment_id=gw_pid,
        key_secret=settings.razorpay_key_secret or "",
    )
    view = verify_payment(
        user_clean_db,
        user.id,
        settings,
        razorpay_order_id=payment.gateway_order_id,
        razorpay_payment_id=gw_pid,
        razorpay_signature=sig,
        razorpay_client=fake,
    )
    assert view.status == "CAPTURED"
    assert view.refund_status == "PROCESSING"
    assert len(fake.create_refund_calls) == 1


def test_concurrent_cancel_and_webhook_capture_never_loses_refund(
    seeded_engine, user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _rzp_settings(monkeypatch)
    user, order = _mk_order(user_clean_db, status="PLACED")
    payment = _mk_payment(user_clean_db, order, status="PENDING")
    order_id = order.id
    user_id = user.id
    gw_oid = payment.gateway_order_id
    amount_paise = inr_to_paise(payment.amount)
    gw_pid = f"pay_race_{uuid.uuid4().hex[:8]}"
    fake = SmartFakeRazorpay()

    raw, sig, eid = _signed_raw_webhook(
        settings.razorpay_webhook_secret or "",
        f"evt_race_{uuid.uuid4().hex[:8]}",
        {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": gw_pid,
                        "order_id": gw_oid,
                        "amount": amount_paise,
                        "currency": "INR",
                    }
                }
            },
        },
    )
    SessionLocal = sessionmaker(bind=seeded_engine, expire_on_commit=False)

    def _do_cancel():
        with SessionLocal() as s:
            return cancel_order(s, user_id, order_id, settings=settings, razorpay_client=fake)

    def _do_webhook():
        with SessionLocal() as s:
            return process_webhook(
                s,
                settings,
                raw_body=raw,
                signature_header=sig,
                event_id_header=eid,
                razorpay_client=fake,
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_do_cancel)
        f2 = pool.submit(_do_webhook)
        f1.result()
        f2.result()

    with SessionLocal() as check:
        o = check.get(Order, order_id)
        p = check.get(Payment, payment.id)
        assert o is not None and o.status == "CANCELLED"
        assert p is not None and p.status == "CAPTURED"
        refunds = list(check.scalars(select(Refund).where(Refund.payment_id == p.id)).all())
        # Strict invariant: EXACTLY ONE durable refund obligation, never zero and never two.
        assert len(refunds) == 1


# --- 2. Late capture after local FAILED & multiple captured attempts ---

def test_create_payment_reconciles_locally_failed_attempt_captured_at_gateway(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _rzp_settings(monkeypatch)
    fake = SmartFakeRazorpay()
    user, order = _mk_order(user_clean_db, status="PLACED")
    failed_attempt = _mk_payment(user_clean_db, order, status="FAILED", verified=False)
    gw_pid = f"pay_recovered_{uuid.uuid4().hex[:8]}"
    fake.order_payments[failed_attempt.gateway_order_id] = [
        GatewayPayment(
            id=gw_pid,
            order_id=failed_attempt.gateway_order_id,
            amount_paise=inr_to_paise(order.total),
            currency="INR",
            status="captured",
        )
    ]

    with pytest.raises(CommerceError) as exc:
        create_payment(user_clean_db, user, settings, order_id=order.id, razorpay_client=fake)
    assert exc.value.code == "ORDER_ALREADY_PAID"
    user_clean_db.refresh(failed_attempt)
    assert failed_attempt.status == "CAPTURED"
    assert failed_attempt.gateway_payment_id == gw_pid


def test_two_captured_attempts_create_refund_for_excess_and_both_on_cancel(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _rzp_settings(monkeypatch)
    fake = SmartFakeRazorpay()
    user, order = _mk_order(user_clean_db, status="PLACED", total=Decimal("300.00"))
    p1 = _mk_payment(
        user_clean_db, order, status="CAPTURED", verified=True, gw_payment_id="pay_multi_1"
    )
    p2 = _mk_payment(user_clean_db, order, status="FAILED", verified=False)

    # Late webhook captures p2 on an active order that already has p1 CAPTURED -> p2 MUST get refund.
    raw, sig, eid = _signed_raw_webhook(
        settings.razorpay_webhook_secret or "",
        "evt_multi_cap_2",
        {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_multi_2",
                        "order_id": p2.gateway_order_id,
                        "amount": inr_to_paise(p2.amount),
                        "currency": "INR",
                    }
                }
            },
        },
    )
    process_webhook(
        user_clean_db, settings, raw_body=raw, signature_header=sig, event_id_header=eid, razorpay_client=fake
    )
    assert user_clean_db.scalar(select(Refund).where(Refund.payment_id == p1.id)) is None
    rf2 = user_clean_db.scalar(select(Refund).where(Refund.payment_id == p2.id))
    assert rf2 is not None and rf2.initiated_by == "overpayment_duplicate_capture"

    # Cancelling the order now ensures p1 ALSO gets its own unique refund obligation.
    cancel_order(user_clean_db, user.id, order.id, settings=settings, razorpay_client=fake)
    rf1 = user_clean_db.scalar(select(Refund).where(Refund.payment_id == p1.id))
    assert rf1 is not None and rf1.id != rf2.id
    assert len(user_clean_db.scalars(select(Refund).where(Refund.order_id == order.id)).all()) == 2


# --- 3. Refund recovery, ambiguous timeout reconciliation, strict webhook & auth ---

def test_ambiguous_timeout_reconciles_before_retry_without_duplicate_refund(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _rzp_settings(monkeypatch)
    fake = SmartFakeRazorpay()
    fake.timeout_on_create_refund = True
    fake.record_refund_even_on_timeout = True  # Gateway actually created refund despite HTTP timeout!

    user, order = _mk_order(user_clean_db, status="PLACED")
    payment = _mk_payment(
        user_clean_db, order, status="CAPTURED", verified=True, gw_payment_id="pay_ambig_1"
    )
    res = cancel_order(user_clean_db, user.id, order.id, settings=settings, razorpay_client=fake)
    assert res.refund_status == "FAILED"
    assert len(fake.create_refund_calls) == 1

    # Simulate gateway settling the refund and clearing next_retry_at for recovery sweep.
    rf = user_clean_db.get(Refund, res.refund_id)
    assert rf is not None
    existing_gw_rf = fake.refunds_by_payment["pay_ambig_1"][0]
    fake.refunds_by_payment["pay_ambig_1"][0] = GatewayRefund(
        id=existing_gw_rf.id,
        payment_id=existing_gw_rf.payment_id,
        amount_paise=existing_gw_rf.amount_paise,
        currency=existing_gw_rf.currency,
        status="processed",
        receipt=existing_gw_rf.receipt,
        notes=existing_gw_rf.notes,
    )
    rf.next_retry_at = utc_now() - timedelta(seconds=1)
    user_clean_db.commit()

    stats = recover_pending_refunds(
        user_clean_db, settings, max_items=10, razorpay_client=fake
    )
    assert stats["completed"] == 1
    # CRITICAL: recovery reconciled via GET list and did NOT issue a second POST /refund!
    assert len(fake.create_refund_calls) == 1
    user_clean_db.refresh(rf)
    user_clean_db.refresh(payment)
    assert rf.status == "COMPLETED"
    assert payment.status == "REFUNDED"
    audits = list(
        user_clean_db.scalars(select(RefundAuditLog).where(RefundAuditLog.refund_id == rf.id)).all()
    )
    assert len(audits) >= 3


def test_refund_webhook_without_refund_id_ignored_and_delivery_operator_denied_retry(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _rzp_settings(monkeypatch)
    fake = SmartFakeRazorpay()
    _user, order = _mk_order(user_clean_db, status="CANCELLED")
    payment = _mk_payment(
        user_clean_db, order, status="CAPTURED", verified=True, gw_payment_id="pay_strict_wh"
    )
    rf = Refund(
        payment_id=payment.id,
        order_id=order.id,
        user_id=payment.user_id,
        idempotency_key=f"refund_{payment.id}",
        gateway="razorpay",
        amount=payment.amount,
        currency="INR",
        status="FAILED",
        initiated_by="customer_cancel",
    )
    user_clean_db.add(rf)
    user_clean_db.commit()

    # Webhook missing refund.entity.id MUST be ignored (no fallback to latest refund).
    raw, sig, eid = _signed_raw_webhook(
        settings.razorpay_webhook_secret or "",
        "evt_no_rfid",
        {
            "event": "refund.processed",
            "payload": {
                "refund": {
                    "entity": {
                        "payment_id": "pay_strict_wh",
                        "amount": inr_to_paise(payment.amount),
                        "currency": "INR",
                    }
                }
            },
        },
    )
    ack = process_webhook(user_clean_db, settings, raw_body=raw, signature_header=sig, event_id_header=eid)
    assert ack.status == "ignored"
    user_clean_db.refresh(rf)
    assert rf.status == "FAILED"

    # Delivery operator MUST NOT have global financial refund retry authority.
    del_op = User(
        email=f"delop-{uuid.uuid4().hex[:6]}@example.com",
        password_hash="not-used",
        full_name="Delivery Ops",
        role="delivery_operator",
        is_active=True,
    )
    user_clean_db.add(del_op)
    user_clean_db.commit()
    with pytest.raises(CommerceError) as exc:
        initiate_or_retry_refund(
            user_clean_db, payment_id=payment.id, actor=del_op, settings=settings, razorpay_client=fake
        )
    assert exc.value.status_code == 404


# --- 4. GPS provenance spoofing, freshness expiration & stop-sharing ---

def test_gps_spoofing_freshness_expiry_and_stop_sharing(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GPS_FRESHNESS_SECONDS", "30")
    get_settings.cache_clear()
    settings = get_settings()
    try:
        seed_operations(user_clean_db, reset_partner_status=True, app_env="test", dev_random=True)
        cust, order = _mk_order(user_clean_db, status="OUT_FOR_DELIVERY")
        partner = user_clean_db.scalar(
            select(DeliveryPartner).where(DeliveryPartner.city == "Bengaluru")
        )
        rest = user_clean_db.get(Restaurant, "R001")
        assert partner is not None and rest is not None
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
        user_clean_db.add(delivery)
        user_clean_db.commit()

        # Client tries to claim source="gps" — server coerces to "operator_reported" (unattested).
        update_operator_delivery_location(
            user_clean_db,
            delivery.id,
            settings,
            latitude=12.97,
            longitude=77.59,
            accuracy_meters=12.0,
            source="gps",
        )
        snap = build_order_tracking_snapshot(user_clean_db, order.id, cust, settings)
        assert snap.location_source == "operator_reported"
        assert snap.location_stale is False
        assert "UNATTESTED" in snap.tracking_mode_label
        assert "hardware-verified" in snap.simulation_disclosure

        # Force staleness -> automatically drops out of live status.
        user_clean_db.refresh(partner)
        partner.location_updated_at = utc_now() - timedelta(seconds=120)
        user_clean_db.commit()
        stale_snap = build_order_tracking_snapshot(user_clean_db, order.id, cust, settings)
        assert stale_snap.is_live_gps is False
        assert stale_snap.location_stale is True
        assert "STALE" in stale_snap.tracking_mode_label

        # Stop-sharing resets server provenance back to simulated.
        stop_operator_delivery_location(user_clean_db, delivery.id)
        stopped_snap = build_order_tracking_snapshot(user_clean_db, order.id, cust, settings)
        assert stopped_snap.location_source == "simulated"
        assert stopped_snap.is_live_gps is False
    finally:
        monkeypatch.setenv("GPS_FRESHNESS_SECONDS", "60")
        get_settings.cache_clear()


# --- 5. Eval account atomic quota, trusted proxy, legacy NULL expiry ---

def test_eval_legacy_null_expiry_rejected_and_cleaned_up(
    client: TestClient, user_clean_db: Session
) -> None:
    from app.auth.security import create_access_token

    legacy = User(
        email=f"legacy-eval-{uuid.uuid4().hex[:8]}@eval.twiggy-genie.local",
        password_hash=hash_password(secrets.token_urlsafe(24)),
        full_name="Legacy Eval",
        role="customer",
        is_active=True,
        is_eval=True,
        eval_expires_at=None,
    )
    user_clean_db.add(legacy)
    user_clean_db.flush()
    user_clean_db.add(
        UserProfile(user_id=legacy.id, diet="veg", allergens=[], city="Bengaluru")
    )
    user_clean_db.commit()

    tok = create_access_token(user_id=legacy.id, settings=get_settings(), is_eval=True)
    resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert resp.status_code == 401

    stats = cleanup_expired_eval_accounts(user_clean_db)
    assert stats["deleted"] >= 1
    assert user_clean_db.get(User, legacy.id) is None


def test_trusted_proxy_ip_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    def _req(peer: str, xff: str | None) -> Request:
        headers = [(b"x-forwarded-for", xff.encode())] if xff else []
        scope = {"type": "http", "method": "GET", "path": "/", "headers": headers, "client": (peer, 12345)}
        return Request(scope)

    # Without trusted proxy, X-Forwarded-For is completely ignored (prevents spoofing).
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "")
    get_settings.cache_clear()
    s_untrusted = get_settings()
    assert get_client_ip(_req("203.0.113.9", "1.2.3.4"), s_untrusted) == "203.0.113.9"

    # With trusted proxy CIDR, walks right-to-left skipping trusted hops.
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.0/8,172.16.0.1")
    get_settings.cache_clear()
    s_trusted = get_settings()
    assert (
        get_client_ip(_req("10.0.0.5", "9.9.9.9, 198.51.100.7, 172.16.0.1"), s_trusted)
        == "198.51.100.7"
    )
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "")
    get_settings.cache_clear()


def test_concurrent_eval_quota_enforced_atomically(
    client: TestClient, seeded_engine, user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    reset_all_rate_limiters(user_clean_db)
    monkeypatch.setenv("EVAL_TOKEN_ENABLED", "true")
    monkeypatch.setenv("EVAL_MAX_ACCOUNTS", "2")
    monkeypatch.setenv("EVAL_RATE_LIMIT_PER_MINUTE", "50")
    get_settings.cache_clear()
    try:
        def _hit(_i: int) -> int:
            r = client.post(
                "/api/eval/token",
                headers={"X-Eval-Key": os.environ["EVAL_API_KEY"]},
                json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
            )
            return r.status_code

        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            statuses = list(pool.map(_hit, range(5)))

        assert statuses.count(200) == 2
        assert statuses.count(429) == 3
    finally:
        monkeypatch.setenv("EVAL_MAX_ACCOUNTS", "500")
        monkeypatch.setenv("EVAL_RATE_LIMIT_PER_MINUTE", "200")
        get_settings.cache_clear()
        reset_all_rate_limiters(user_clean_db)


def test_concurrent_db_rate_limit_is_atomic_per_client_key(user_clean_db: Session) -> None:
    """Concurrent workers must not all pass the same count-then-insert limit."""
    engine = user_clean_db.get_bind()
    SessionFactory = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    barrier = threading.Barrier(8)
    key = f"rate-limit-race-{uuid.uuid4()}"

    def _hit(_index: int) -> bool:
        with SessionFactory() as session:
            barrier.wait(timeout=10)
            allowed, _retry_after = check_db_rate_limit(
                session,
                bucket="auth_login",
                client_key=key,
                max_requests=1,
                window_seconds=60,
            )
            return allowed

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_hit, range(8)))

    assert outcomes.count(True) == 1
    assert outcomes.count(False) == 7


# --- 6. Restaurant order pagination, prod config & operator password rotation ---

def test_restaurant_orders_pagination_and_authorization(
    client: TestClient, user_clean_db: Session
) -> None:
    pw1 = secrets.token_urlsafe(16)
    pw2 = secrets.token_urlsafe(16)
    pw_del = secrets.token_urlsafe(16)
    seed_operations(
        user_clean_db,
        reset_partner_status=True,
        app_env="test",
        password_overrides={
            "DEMO_OPERATOR_R001_PASSWORD": pw1,
            "DEMO_OPERATOR_R002_PASSWORD": pw2,
            "DEMO_DELIVERY_OPERATOR_PASSWORD": pw_del,
        },
    )
    user, _ = _mk_order(user_clean_db, restaurant_id="R001")
    for _ in range(4):
        _mk_order(user_clean_db, restaurant_id="R001", user=user)

    login = client.post(
        "/api/auth/login",
        json={"email": "operator.r001@twiggy-demo.example.com", "password": pw1},
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    p1 = client.get("/api/restaurant/orders?limit=2&offset=0", headers=headers)
    assert p1.status_code == 200
    b1 = p1.json()
    assert len(b1["orders"]) == 2
    assert b1["total_count"] == 5
    assert b1["has_more"] is True

    p3 = client.get("/api/restaurant/orders?limit=2&offset=4", headers=headers)
    assert p3.status_code == 200
    b3 = p3.json()
    assert len(b3["orders"]) == 1
    assert b3["has_more"] is False

    # Cap at 100
    assert client.get("/api/restaurant/orders?limit=101", headers=headers).status_code == 422

    # Unauthenticated rejected
    assert client.get("/api/restaurant/orders").status_code == 401

    # Rotate operator password safely without losing records
    new_pw1 = secrets.token_urlsafe(16)
    seed_demo_operators(
        user_clean_db,
        app_env="test",
        rotate_existing=True,
        password_overrides={
            "DEMO_OPERATOR_R001_PASSWORD": new_pw1,
            "DEMO_OPERATOR_R002_PASSWORD": pw2,
            "DEMO_DELIVERY_OPERATOR_PASSWORD": pw_del,
        },
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "operator.r001@twiggy-demo.example.com", "password": pw1},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"email": "operator.r001@twiggy-demo.example.com", "password": new_pw1},
        ).status_code
        == 200
    )


def test_prod_config_rejects_sqlite_http_localhost_and_missing_webhook_secret() -> None:
    base = {
        "_env_file": None,
        "database_url": "postgresql+psycopg://u:p@db.example.com/app",
        "jwt_secret_key": secrets.token_urlsafe(32),
        "app_env": "production",
        "cors_origins": "https://app.example.com",
        "razorpay_key_id": "",
        "razorpay_key_secret": "",
        "razorpay_webhook_secret": "",
    }

    with pytest.raises(ValueError, match="SQLite"):
        Settings(**{**base, "database_url": "sqlite:///prod.db"}).validate_runtime_security()

    with pytest.raises(ValueError, match="https://"):
        Settings(**{**base, "cors_origins": "http://app.example.com"}).validate_runtime_security()

    with pytest.raises(ValueError, match="localhost"):
        Settings(**{**base, "cors_origins": "https://localhost:5173"}).validate_runtime_security()

    with pytest.raises(ValueError, match="RAZORPAY_WEBHOOK_SECRET"):
        Settings(
            **{
                **base,
                "razorpay_key_id": "rzp_live_id",
                "razorpay_key_secret": "rzp_live_secret",
                "razorpay_webhook_secret": "",
            }
        ).validate_runtime_security()
