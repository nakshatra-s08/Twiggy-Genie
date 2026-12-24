"""H1 regression tests: idempotent refund lifecycle on cancel/reject, retries, and webhooks."""

from __future__ import annotations

import json
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.security import hash_password
from app.commerce.errors import CommerceError
from app.commerce.orders import cancel_order, reject_restaurant_order
from app.config import Settings, get_settings
from app.database.models import Dish, Order, User, UserProfile
from app.payments.models import Payment, Refund
from app.payments.razorpay_client import (
    GatewayOrder,
    GatewayPayment,
    GatewayRefund,
    compute_payment_signature,
    compute_webhook_signature,
)
from app.payments.service import initiate_or_retry_refund, inr_to_paise, process_webhook


class FakeRefundRazorpayClient:
    def __init__(self, *, fail_refund: bool = False, refund_status: str = "pending") -> None:
        self.key_id = "rzp_test_mock_key"
        self.fail_refund = fail_refund
        self.refund_status = refund_status
        self.refund_calls: list[dict[str, object]] = []

    def create_order(self, *, amount_paise, currency, receipt, notes=None):
        return GatewayOrder(id="order_mock_1", amount_paise=amount_paise, currency=currency, status="created")

    def fetch_payment(self, payment_id: str):
        raise NotImplementedError

    def create_refund(self, *, payment_id, amount_paise, receipt, notes=None):
        self.refund_calls.append(
            {"payment_id": payment_id, "amount_paise": amount_paise, "receipt": receipt}
        )
        if self.fail_refund:
            raise CommerceError("PAYMENT_GATEWAY_ERROR", "Gateway rejected refund.", status_code=502)
        return GatewayRefund(
            id=f"rfnd_{uuid.uuid4().hex[:10]}",
            payment_id=payment_id,
            amount_paise=amount_paise,
            currency="INR",
            status=self.refund_status,
        )

    def fetch_refund(self, payment_id: str, refund_id: str):
        raise NotImplementedError


def _make_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    monkeypatch.setenv("RAZORPAY_KEY_ID", "rzp_test_mock_key")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "rzp_secret_mock_value_12345")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "whsec_mock_secret_12345")
    get_settings.cache_clear()
    return get_settings()


def _create_user_and_order(
    session: Session,
    *,
    payment_status: str | None = "CAPTURED",
    signature_verified: bool = True,
) -> tuple[User, Order, Payment | None]:
    dish = session.scalar(select(Dish).where(Dish.restaurant_id == "R001"))
    assert dish is not None

    user = User(
        email=f"cust-{uuid.uuid4().hex[:8]}@example.com",
        password_hash=hash_password("StrongTestPass!123"),
        full_name="Refund Tester",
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
            address="12 MG Road, Bengaluru",
            latitude=12.9716,
            longitude=77.5946,
        )
    )
    from app.database.models import Cart, CartItem, Confirmation, OrderItem

    cart = Cart(user_id=user.id, restaurant_id="R001", status="CHECKED_OUT", version=1)
    session.add(cart)
    session.flush()
    conf = Confirmation(
        confirmation_id=uuid.uuid4().hex,
        user_id=user.id,
        cart_id=cart.id,
        cart_version=1,
        cart_snapshot_hash="a" * 64,
        total_snapshot=Decimal("250.00"),
        requires_high_value_confirm=False,
        expires_at=user.created_at,
    )
    session.add(conf)
    session.flush()
    order = Order(
        user_id=user.id,
        restaurant_id="R001",
        cart_id=cart.id,
        confirmation_pk=conf.id,
        status="PLACED",
        subtotal=Decimal("250.00"),
        delivery_fee=Decimal("0.00"),
        total=Decimal("250.00"),
        eta_minutes=25,
        eta_is_approximate=False,
        distance_km=Decimal("2.50"),
        delivery_address="12 MG Road, Bengaluru",
        delivery_city="Bengaluru",
        delivery_latitude=12.9716,
        delivery_longitude=77.5946,
    )
    session.add(order)
    session.flush()
    session.add(
        OrderItem(
            order_id=order.id,
            dish_id=dish.id,
            dish_name_snapshot=dish.name,
            unit_price_snapshot=Decimal("250.00"),
            quantity=1,
            line_total=Decimal("250.00"),
            veg_type_snapshot="veg",
            jain_friendly_snapshot=True,
            allergens_snapshot=[],
        )
    )

    payment: Payment | None = None
    if payment_status is not None:
        payment = Payment(
            order_id=order.id,
            user_id=user.id,
            gateway="razorpay",
            gateway_order_id=f"order_{uuid.uuid4().hex[:12]}",
            gateway_payment_id=f"pay_{uuid.uuid4().hex[:12]}",
            amount=Decimal("250.00"),
            currency="INR",
            status=payment_status,
            signature_verified=signature_verified,
        )
        session.add(payment)
    session.commit()
    return user, order, payment


def _signed_webhook_call(
    session: Session,
    settings: Settings,
    *,
    event_id: str,
    event_type: str,
    payment: Payment,
    refund_id: str,
    amount_paise: int,
    currency: str = "INR",
    override_payment_id: str | None = None,
):
    payload = {
        "event": event_type,
        "payload": {
            "refund": {
                "entity": {
                    "id": refund_id,
                    "payment_id": override_payment_id or payment.gateway_payment_id,
                    "amount": amount_paise,
                    "currency": currency,
                    "status": "processed" if event_type == "refund.processed" else "failed",
                    "error_description": "Bank declined refund" if event_type == "refund.failed" else None,
                }
            }
        },
    }
    raw = json.dumps(payload).encode("utf-8")
    sig = compute_webhook_signature(raw_body=raw, webhook_secret=settings.razorpay_webhook_secret or "")
    return process_webhook(
        session,
        settings,
        raw_body=raw,
        signature_header=sig,
        event_id_header=event_id,
    )


def test_cancel_paid_order_initiates_processing_refund_not_completed(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(monkeypatch)
    user, order, payment = _create_user_and_order(user_clean_db, payment_status="CAPTURED")
    assert payment is not None
    # Even if Razorpay API returns status="processed", we must wait for webhook confirmation.
    fake = FakeRefundRazorpayClient(refund_status="processed")

    result = cancel_order(
        user_clean_db,
        user.id,
        order.id,
        reason="Changed mind",
        settings=settings,
        razorpay_client=fake,
    )
    assert result.status == "CANCELLED"
    assert result.refund_id is not None
    assert result.refund_status == "PROCESSING"
    assert result.refund_amount == Decimal("250.00")
    assert len(fake.refund_calls) == 1

    # Payment stays CAPTURED until refund.processed webhook arrives.
    user_clean_db.refresh(payment)
    assert payment.status == "CAPTURED"

    refund = user_clean_db.get(Refund, result.refund_id)
    assert refund is not None
    assert refund.gateway_refund_id is not None
    assert refund.completed_at is None


def test_reject_paid_order_initiates_processing_refund(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(monkeypatch)
    _user, order, payment = _create_user_and_order(user_clean_db, payment_status="CAPTURED")
    assert payment is not None
    fake = FakeRefundRazorpayClient()

    view = reject_restaurant_order(
        user_clean_db,
        "R001",
        order.id,
        reason="Out of stock",
        settings=settings,
        razorpay_client=fake,
    )
    assert view.status == "REJECTED"
    assert view.refund_status == "PROCESSING"
    assert view.refund_amount == Decimal("250.00")
    assert len(fake.refund_calls) == 1


def test_cancel_unpaid_order_does_not_initiate_refund(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(monkeypatch)
    user, order, _payment = _create_user_and_order(user_clean_db, payment_status="CREATED", signature_verified=False)
    fake = FakeRefundRazorpayClient()

    result = cancel_order(user_clean_db, user.id, order.id, settings=settings, razorpay_client=fake)
    assert result.status == "CANCELLED"
    assert result.refund_id is None
    assert len(fake.refund_calls) == 0
    assert user_clean_db.scalars(select(Refund)).all() == []


def test_duplicate_cancel_and_retry_are_idempotent(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(monkeypatch)
    user, order, payment = _create_user_and_order(user_clean_db, payment_status="CAPTURED")
    assert payment is not None
    fake = FakeRefundRazorpayClient()

    res = cancel_order(user_clean_db, user.id, order.id, settings=settings, razorpay_client=fake)
    assert res.refund_status == "PROCESSING"
    assert len(fake.refund_calls) == 1

    # Second cancel fails with CANNOT_CANCEL and creates no duplicate refund.
    with pytest.raises(CommerceError) as exc:
        cancel_order(user_clean_db, user.id, order.id, settings=settings, razorpay_client=fake)
    assert exc.value.code == "CANNOT_CANCEL"

    # Retrying refund while PROCESSING returns existing refund without calling gateway again.
    retry = initiate_or_retry_refund(
        user_clean_db, payment_id=payment.id, actor=user, settings=settings, razorpay_client=fake
    )
    assert retry.id == res.refund_id
    assert retry.status == "PROCESSING"
    assert len(fake.refund_calls) == 1


def test_gateway_failure_leaves_failed_refund_and_allows_retry(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(monkeypatch)
    user, order, payment = _create_user_and_order(user_clean_db, payment_status="CAPTURED")
    assert payment is not None

    failing = FakeRefundRazorpayClient(fail_refund=True)
    res = cancel_order(user_clean_db, user.id, order.id, settings=settings, razorpay_client=failing)
    assert res.status == "CANCELLED"
    assert res.refund_status == "FAILED"

    refund_row = user_clean_db.get(Refund, res.refund_id)
    assert refund_row is not None and refund_row.failure_reason

    working = FakeRefundRazorpayClient(fail_refund=False)
    retried = initiate_or_retry_refund(
        user_clean_db, payment_id=payment.id, actor=user, settings=settings, razorpay_client=working
    )
    assert retried.id == res.refund_id
    assert retried.status == "PROCESSING"
    assert retried.failure_reason is None
    assert len(working.refund_calls) == 1


def test_refund_webhooks_processed_duplicate_and_mismatch(
    user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _make_settings(monkeypatch)
    user, order, payment = _create_user_and_order(user_clean_db, payment_status="CAPTURED")
    assert payment is not None
    fake = FakeRefundRazorpayClient()
    res = cancel_order(user_clean_db, user.id, order.id, settings=settings, razorpay_client=fake)
    refund = user_clean_db.get(Refund, res.refund_id)
    assert refund is not None and refund.gateway_refund_id is not None

    # Amount mismatch ignored.
    mismatch = _signed_webhook_call(
        user_clean_db,
        settings,
        event_id="evt_rf_mismatch",
        event_type="refund.processed",
        payment=payment,
        refund_id=refund.gateway_refund_id,
        amount_paise=100,
    )
    assert mismatch.status == "ignored"
    user_clean_db.refresh(refund)
    user_clean_db.refresh(payment)
    assert refund.status == "PROCESSING"
    assert payment.status == "CAPTURED"

    # Valid refund.processed completes refund and marks payment REFUNDED.
    ok = _signed_webhook_call(
        user_clean_db,
        settings,
        event_id="evt_rf_ok",
        event_type="refund.processed",
        payment=payment,
        refund_id=refund.gateway_refund_id,
        amount_paise=inr_to_paise(payment.amount),
    )
    assert ok.status == "processed"
    assert ok.refund_status == "COMPLETED"
    assert ok.payment_status == "REFUNDED"

    # Duplicate event ignored idempotently.
    dup = _signed_webhook_call(
        user_clean_db,
        settings,
        event_id="evt_rf_ok",
        event_type="refund.processed",
        payment=payment,
        refund_id=refund.gateway_refund_id,
        amount_paise=inr_to_paise(payment.amount),
    )
    assert dup.status == "duplicate"

    # Out-of-order refund.failed after COMPLETED cannot regress state.
    late_fail = _signed_webhook_call(
        user_clean_db,
        settings,
        event_id="evt_rf_late_fail",
        event_type="refund.failed",
        payment=payment,
        refund_id=refund.gateway_refund_id,
        amount_paise=inr_to_paise(payment.amount),
    )
    assert late_fail.status == "processed"
    assert late_fail.refund_status == "COMPLETED"
    assert late_fail.payment_status == "REFUNDED"


def test_refund_endpoint_auth_and_isolation(
    client: TestClient, user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _make_settings(monkeypatch)
    _owner, order, payment = _create_user_and_order(user_clean_db, payment_status="CAPTURED")
    assert payment is not None

    # Unauthenticated rejected.
    unauth = client.post(f"/api/payments/{payment.id}/refund")
    assert unauth.status_code == 401

    # Another customer cannot trigger or view refund.
    other = client.post(
        "/api/auth/signup",
        json={
            "email": "other-refund@example.com",
            "password": "StrongPassword!123",
            "full_name": "Other User",
            "diet": "veg",
            "city": "Bengaluru",
        },
    )
    assert other.status_code == 201
    other_token = other.json()["access_token"]
    cross = client.post(
        f"/api/payments/{payment.id}/refund",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert cross.status_code == 404
    _ = order
