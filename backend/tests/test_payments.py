"""Phase 6 Razorpay payment integration & security tests (mocked gateway, zero live charges)."""

from __future__ import annotations

import concurrent.futures
import json
import uuid
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.database.models import Order
from app.payments import service as payment_service
from app.payments.models import Payment, PaymentWebhookEvent
from app.payments.razorpay_client import (
    GatewayOrder,
    GatewayPayment,
    compute_payment_signature,
    compute_webhook_signature,
)

TEST_KEY_ID = "rzp_test_mock_key_id"
TEST_KEY_SECRET = "mock_razorpay_key_secret_for_tests_only"
TEST_WEBHOOK_SECRET = "mock_razorpay_webhook_secret_distinct_key"


class FakeRazorpayClient:
    """Deterministic in-memory Razorpay client double for payment tests."""

    def __init__(self, key_id: str = TEST_KEY_ID) -> None:
        self.key_id = key_id
        self.orders: dict[str, GatewayOrder] = {}
        self.payments: dict[str, GatewayPayment] = {}
        self.create_calls = 0
        self.override_order_amount_paise: int | None = None
        self.override_order_currency: str | None = None

    def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: dict[str, str] | None = None,
    ) -> GatewayOrder:
        self.create_calls += 1
        oid = f"order_test_{self.create_calls}_{uuid.uuid4().hex[:8]}"
        order = GatewayOrder(
            id=oid,
            amount_paise=(
                self.override_order_amount_paise
                if self.override_order_amount_paise is not None
                else amount_paise
            ),
            currency=self.override_order_currency or currency,
            status="created",
        )
        self.orders[oid] = order
        return order

    def seed_payment(
        self,
        *,
        payment_id: str,
        order_id: str,
        amount_paise: int,
        currency: str = "INR",
        status: str = "captured",
        error_description: str | None = None,
    ) -> GatewayPayment:
        gw = GatewayPayment(
            id=payment_id,
            order_id=order_id,
            amount_paise=amount_paise,
            currency=currency,
            status=status,
            error_description=error_description,
        )
        self.payments[payment_id] = gw
        return gw

    def fetch_payment(self, payment_id: str) -> GatewayPayment:
        return self.payments[payment_id]


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_user_token(client: TestClient, *, diet: str = "veg") -> str:
    import os

    resp = client.post(
        "/api/eval/token",
        headers={"X-Eval-Key": os.environ["EVAL_API_KEY"]},
        json={"diet": diet, "allergens": [], "city": "Bengaluru", "budget": 600},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _place_test_order(client: TestClient, token: str, dish_id: str = "D0001", quantity: int = 1) -> dict[str, Any]:
    add = client.post(
        "/api/cart/items",
        headers=_auth_header(token),
        json={"dish_id": dish_id, "quantity": quantity},
    )
    assert add.status_code == 201, add.text
    preview = client.post("/api/orders/preview", headers=_auth_header(token))
    assert preview.status_code == 200, preview.text
    placed = client.post(
        "/api/orders",
        headers=_auth_header(token),
        json={"confirmation_id": preview.json()["confirmation_id"]},
    )
    assert placed.status_code == 201, placed.text
    return placed.json()


@pytest.fixture()
def fake_razorpay(monkeypatch: pytest.MonkeyPatch) -> FakeRazorpayClient:
    fake = FakeRazorpayClient()
    monkeypatch.setenv("RAZORPAY_KEY_ID", TEST_KEY_ID)
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", TEST_KEY_SECRET)
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", TEST_WEBHOOK_SECRET)
    get_settings.cache_clear()
    monkeypatch.setattr(payment_service, "build_razorpay_client", lambda _settings: fake)
    yield fake
    get_settings.cache_clear()


def _sign_webhook(body_bytes: bytes, secret: str = TEST_WEBHOOK_SECRET) -> str:
    return compute_webhook_signature(raw_body=body_bytes, webhook_secret=secret)


def test_payment_creation_and_duplicate_reuse(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    order = _place_test_order(client, tok)
    expected_paise = int((Decimal(str(order["total"])) * 100).to_integral_exact())

    resp = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["order_id"] == order["order_id"]
    assert data["gateway"] == "razorpay"
    assert data["key_id"] == TEST_KEY_ID
    assert data["amount_paise"] == expected_paise
    assert data["currency"] == "INR"
    assert data["status"] == "CREATED"
    assert data["reused"] is False
    # Secret keys must never leak in API responses.
    serialized = json.dumps(data)
    assert TEST_KEY_SECRET not in serialized
    assert TEST_WEBHOOK_SECRET not in serialized

    # Second call for same unpaid order reuses gateway order instead of duplicating.
    resp2 = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    )
    assert resp2.status_code == 201
    assert resp2.json()["gateway_order_id"] == data["gateway_order_id"]
    assert resp2.json()["reused"] is True
    assert fake_razorpay.create_calls == 1


def test_payment_cross_user_and_invalid_state_rejected(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok_a = _make_user_token(client)
    tok_b = _make_user_token(client)
    order = _place_test_order(client, tok_a)

    # Another user cannot create a payment for User A's order.
    cross_create = client.post(
        "/api/payments/create",
        headers=_auth_header(tok_b),
        json={"order_id": order["order_id"]},
    )
    assert cross_create.status_code == 404

    # User A creates payment, User B cannot read or verify it.
    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok_a),
        json={"order_id": order["order_id"]},
    ).json()
    assert client.get(f"/api/payments/{created['payment_id']}", headers=_auth_header(tok_b)).status_code == 404
    assert client.get(f"/api/payments/{created['payment_id']}", headers=_auth_header(tok_a)).status_code == 200

    # Cancel order -> cannot initiate payment for a cancelled order.
    order2 = _place_test_order(client, tok_a)
    assert client.post(f"/api/orders/{order2['order_id']}/cancel", headers=_auth_header(tok_a)).status_code == 200
    cancelled_pay = client.post(
        "/api/payments/create",
        headers=_auth_header(tok_a),
        json={"order_id": order2["order_id"]},
    )
    assert cancelled_pay.status_code == 409
    assert cancelled_pay.json()["error"]["code"] == "INVALID_ORDER_STATE"


def test_client_cannot_tamper_amount_or_force_status(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    order = _place_test_order(client, tok)

    # Client-supplied amount/currency rejected at schema boundary.
    tampered_create = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"], "amount": 1, "currency": "USD"},
    )
    assert tampered_create.status_code == 422

    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()
    gw_order_id = created["gateway_order_id"]
    gw_payment_id = "pay_tamper_001"
    sig = compute_payment_signature(
        razorpay_order_id=gw_order_id,
        razorpay_payment_id=gw_payment_id,
        key_secret=TEST_KEY_SECRET,
    )

    # Client cannot inject status="CAPTURED" or custom amount into /verify.
    tampered_verify = client.post(
        "/api/payments/verify",
        headers=_auth_header(tok),
        json={
            "razorpay_order_id": gw_order_id,
            "razorpay_payment_id": gw_payment_id,
            "razorpay_signature": sig,
            "status": "CAPTURED",
        },
    )
    assert tampered_verify.status_code == 422

    # Gateway returning wrong amount is rejected and marks payment FAILED.
    wrong_order = _place_test_order(client, tok)
    fake_razorpay.override_order_amount_paise = 100
    bad_gw = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": wrong_order["order_id"]},
    )
    assert bad_gw.status_code == 502
    assert bad_gw.json()["error"]["code"] == "PAYMENT_AMOUNT_MISMATCH"
    fake_razorpay.override_order_amount_paise = None

    # Amount mismatch during /verify rejects and fails payment.
    fake_razorpay.seed_payment(
        payment_id=gw_payment_id,
        order_id=gw_order_id,
        amount_paise=created["amount_paise"] - 100,
        status="captured",
    )
    mismatch = client.post(
        "/api/payments/verify",
        headers=_auth_header(tok),
        json={
            "payment_id": created["payment_id"],
            "razorpay_order_id": gw_order_id,
            "razorpay_payment_id": gw_payment_id,
            "razorpay_signature": sig,
        },
    )
    assert mismatch.status_code == 409
    assert mismatch.json()["error"]["code"] == "PAYMENT_AMOUNT_MISMATCH"
    fetched = client.get(f"/api/payments/{created['payment_id']}", headers=_auth_header(tok)).json()
    assert fetched["status"] == "FAILED"
    assert fetched["signature_verified"] is False


def test_signature_verification_idempotency_and_processing_gate(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    order = _place_test_order(client, tok)

    # Unpaid order cannot enter restaurant processing.
    blocked = client.post(f"/api/orders/{order['order_id']}/advance", headers=_auth_header(tok))
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "PAYMENT_REQUIRED"

    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()
    gw_order_id = created["gateway_order_id"]
    gw_payment_id = "pay_valid_001"
    fake_razorpay.seed_payment(
        payment_id=gw_payment_id,
        order_id=gw_order_id,
        amount_paise=created["amount_paise"],
        status="captured",
    )

    # Invalid signature (including webhook secret misuse) rejected.
    wrong_sig = compute_payment_signature(
        razorpay_order_id=gw_order_id,
        razorpay_payment_id=gw_payment_id,
        key_secret=TEST_WEBHOOK_SECRET,
    )
    bad = client.post(
        "/api/payments/verify",
        headers=_auth_header(tok),
        json={
            "razorpay_order_id": gw_order_id,
            "razorpay_payment_id": gw_payment_id,
            "razorpay_signature": wrong_sig,
        },
    )
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "INVALID_PAYMENT_SIGNATURE"

    # Still blocked from restaurant processing after invalid verification.
    assert client.post(f"/api/orders/{order['order_id']}/advance", headers=_auth_header(tok)).status_code == 409

    # Valid signature succeeds and marks CAPTURED + signature_verified=True.
    valid_sig = compute_payment_signature(
        razorpay_order_id=gw_order_id,
        razorpay_payment_id=gw_payment_id,
        key_secret=TEST_KEY_SECRET,
    )
    ok = client.post(
        "/api/payments/verify",
        headers=_auth_header(tok),
        json={
            "payment_id": created["payment_id"],
            "razorpay_order_id": gw_order_id,
            "razorpay_payment_id": gw_payment_id,
            "razorpay_signature": valid_sig,
        },
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "CAPTURED"
    assert ok.json()["signature_verified"] is True

    # Duplicate verification is idempotent.
    ok_dup = client.post(
        "/api/payments/verify",
        headers=_auth_header(tok),
        json={
            "payment_id": created["payment_id"],
            "razorpay_order_id": gw_order_id,
            "razorpay_payment_id": gw_payment_id,
            "razorpay_signature": valid_sig,
        },
    )
    assert ok_dup.status_code == 200
    assert ok_dup.json()["id"] == ok.json()["id"]
    assert ok_dup.json()["status"] == "CAPTURED"

    # Creating a new payment after CAPTURED is rejected.
    already_paid = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    )
    assert already_paid.status_code == 409
    assert already_paid.json()["error"]["code"] == "ORDER_ALREADY_PAID"

    # OrderView reflects verified payment, and restaurant processing now succeeds!
    tracked = client.get(f"/api/orders/{order['order_id']}", headers=_auth_header(tok)).json()
    assert tracked["is_paid"] is True
    assert tracked["payment_status"] == "CAPTURED"
    adv = client.post(f"/api/orders/{order['order_id']}/advance", headers=_auth_header(tok))
    assert adv.status_code == 200
    assert adv.json()["status"] == "ACCEPTED"


def test_webhook_signature_idempotency_and_no_state_regression(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    order = _place_test_order(client, tok)
    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()
    gw_order_id = created["gateway_order_id"]

    # payment.captured webhook payload
    captured_payload = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_wh_001",
                    "order_id": gw_order_id,
                    "amount": created["amount_paise"],
                    "currency": "INR",
                    "status": "captured",
                }
            }
        },
    }
    raw_captured = json.dumps(captured_payload, separators=(",", ":")).encode("utf-8")

    # Missing signature rejected.
    assert (
        client.post(
            "/api/payments/webhook",
            content=raw_captured,
            headers={"Content-Type": "application/json"},
        ).status_code
        == 401
    )

    # Signing with checkout key_secret (wrong secret) rejected.
    bad_wh = client.post(
        "/api/payments/webhook",
        content=raw_captured,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": _sign_webhook(raw_captured, secret=TEST_KEY_SECRET),
            "X-Razorpay-Event-Id": "evt_bad_001",
        },
    )
    assert bad_wh.status_code == 401

    # Valid raw-body signature succeeds.
    good_sig = _sign_webhook(raw_captured)
    wh_ok = client.post(
        "/api/payments/webhook",
        content=raw_captured,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": good_sig,
            "X-Razorpay-Event-Id": "evt_cap_001",
        },
    )
    assert wh_ok.status_code == 200, wh_ok.text
    assert wh_ok.json()["status"] == "processed"
    assert wh_ok.json()["payment_status"] == "CAPTURED"

    # Re-delivering the exact same event is strictly idempotent.
    wh_dup = client.post(
        "/api/payments/webhook",
        content=raw_captured,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": good_sig,
            "X-Razorpay-Event-Id": "evt_cap_001",
        },
    )
    assert wh_dup.status_code == 200
    assert wh_dup.json()["status"] == "duplicate"

    # Tampered whitespace changes raw bytes -> signature fails.
    tampered_bytes = raw_captured + b" "
    assert (
        client.post(
            "/api/payments/webhook",
            content=tampered_bytes,
            headers={
                "Content-Type": "application/json",
                "X-Razorpay-Signature": good_sig,
                "X-Razorpay-Event-Id": "evt_tamper_001",
            },
        ).status_code
        == 401
    )

    # Out-of-order payment.failed webhook MUST NOT regress CAPTURED -> FAILED.
    failed_payload = {
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_wh_001",
                    "order_id": gw_order_id,
                    "amount": created["amount_paise"],
                    "currency": "INR",
                    "status": "failed",
                    "error_description": "Delayed failure notice",
                }
            }
        },
    }
    raw_failed = json.dumps(failed_payload).encode("utf-8")
    wh_late_fail = client.post(
        "/api/payments/webhook",
        content=raw_failed,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": _sign_webhook(raw_failed),
            "X-Razorpay-Event-Id": "evt_fail_late_001",
        },
    )
    assert wh_late_fail.status_code == 200
    assert wh_late_fail.json()["payment_status"] == "CAPTURED"

    # Still eligible for restaurant processing.
    assert client.post(f"/api/orders/{order['order_id']}/advance", headers=_auth_header(tok)).status_code == 200

    # Verify DB holds exactly 2 processed webhook events (no duplicate rows).
    events = user_clean_db.scalars(select(PaymentWebhookEvent)).all()
    assert len(events) == 2


def test_failed_payment_allows_retry_without_duplicate_order(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    order = _place_test_order(client, tok)
    attempt1 = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()

    # Mark attempt 1 FAILED via webhook.
    fail_body = json.dumps(
        {
            "event": "payment.failed",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_fail_001",
                        "order_id": attempt1["gateway_order_id"],
                        "amount": attempt1["amount_paise"],
                        "currency": "INR",
                        "status": "failed",
                        "error_description": "Card declined",
                    }
                }
            },
        }
    ).encode("utf-8")
    resp = client.post(
        "/api/payments/webhook",
        content=fail_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": _sign_webhook(fail_body),
            "X-Razorpay-Event-Id": "evt_fail_retry_001",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["payment_status"] == "FAILED"

    # Food order remains PLACED and blocked from restaurant processing.
    assert client.get(f"/api/orders/{order['order_id']}", headers=_auth_header(tok)).json()["status"] == "PLACED"
    assert client.post(f"/api/orders/{order['order_id']}/advance", headers=_auth_header(tok)).status_code == 409

    # Retry creates a new Payment record for the SAME Order (no duplicate food order).
    attempt2 = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()
    assert attempt2["payment_id"] != attempt1["payment_id"]
    assert attempt2["gateway_order_id"] != attempt1["gateway_order_id"]
    assert attempt2["reused"] is False

    orders_in_db = user_clean_db.scalars(select(Order)).all()
    assert len(orders_in_db) == 1
    payments_in_db = user_clean_db.scalars(select(Payment)).all()
    assert len(payments_in_db) == 2


def test_concurrent_payment_verification_is_idempotent(
    client: TestClient, seeded_engine, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    me = client.get("/api/auth/me", headers=_auth_header(tok)).json()
    user_id = uuid.UUID(me["user"]["id"])
    order = _place_test_order(client, tok)
    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()
    gw_order_id = created["gateway_order_id"]
    gw_payment_id = "pay_conc_001"
    sig = compute_payment_signature(
        razorpay_order_id=gw_order_id,
        razorpay_payment_id=gw_payment_id,
        key_secret=TEST_KEY_SECRET,
    )
    fake_razorpay.seed_payment(
        payment_id=gw_payment_id,
        order_id=gw_order_id,
        amount_paise=created["amount_paise"],
        status="captured",
    )

    SessionMaker = sessionmaker(bind=seeded_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    settings = get_settings()

    def _verify() -> str:
        with SessionMaker() as session:
            res = payment_service.verify_payment(
                session,
                user_id,
                settings,
                payment_id=uuid.UUID(created["payment_id"]),
                razorpay_order_id=gw_order_id,
                razorpay_payment_id=gw_payment_id,
                razorpay_signature=sig,
                razorpay_client=fake_razorpay,
            )
            return res.status

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _verify(), range(2)))

    assert results == ["CAPTURED", "CAPTURED"]
    rows = user_clean_db.scalars(select(Payment).where(Payment.order_id == uuid.UUID(order["order_id"]))).all()
    assert len(rows) == 1
    assert rows[0].status == "CAPTURED"
    assert rows[0].signature_verified is True


def test_authorized_cannot_enter_processing_and_refund_webhook_transitions(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    order = _place_test_order(client, tok)
    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()
    gw_order_id = created["gateway_order_id"]

    # payment.authorized sets AUTHORIZED + signature_verified=True, but NOT CAPTURED.
    auth_body = json.dumps(
        {
            "event": "payment.authorized",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_auth_001",
                        "order_id": gw_order_id,
                        "amount": created["amount_paise"],
                        "currency": "INR",
                        "status": "authorized",
                    }
                }
            },
        }
    ).encode("utf-8")
    r_auth = client.post(
        "/api/payments/webhook",
        content=auth_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": _sign_webhook(auth_body),
            "X-Razorpay-Event-Id": "evt_auth_001",
        },
    )
    assert r_auth.status_code == 200
    assert r_auth.json()["payment_status"] == "AUTHORIZED"

    # AUTHORIZED alone must NOT unlock restaurant processing.
    blocked = client.post(f"/api/orders/{order['order_id']}/advance", headers=_auth_header(tok))
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "PAYMENT_REQUIRED"

    # Capture via webhook -> unlocks restaurant processing.
    cap_body = json.dumps(
        {
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_auth_001",
                        "order_id": gw_order_id,
                        "amount": created["amount_paise"],
                        "currency": "INR",
                        "status": "captured",
                    }
                }
            },
        }
    ).encode("utf-8")
    r_cap = client.post(
        "/api/payments/webhook",
        content=cap_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": _sign_webhook(cap_body),
            "X-Razorpay-Event-Id": "evt_cap_from_auth_001",
        },
    )
    assert r_cap.status_code == 200
    assert r_cap.json()["payment_status"] == "CAPTURED"

    # Refund webhook moves CAPTURED -> REFUNDED.
    refund_body = json.dumps(
        {
            "event": "refund.processed",
            "payload": {
                "refund": {
                    "entity": {
                        "id": "rfnd_001",
                        "payment_id": "pay_auth_001",
                        "amount": created["amount_paise"],
                        "currency": "INR",
                    }
                }
            },
        }
    ).encode("utf-8")
    r_ref = client.post(
        "/api/payments/webhook",
        content=refund_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": _sign_webhook(refund_body),
            "X-Razorpay-Event-Id": "evt_rfnd_001",
        },
    )
    assert r_ref.status_code == 200
    assert r_ref.json()["payment_status"] == "REFUNDED"


def test_missing_razorpay_credentials_return_503(
    client: TestClient, user_clean_db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Override with empty strings so values in local backend/.env do not leak into this test.
    monkeypatch.setenv("RAZORPAY_KEY_ID", "")
    monkeypatch.setenv("RAZORPAY_KEY_SECRET", "")
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "")
    get_settings.cache_clear()
    try:
        tok = _make_user_token(client)
        order = _place_test_order(client, tok)
        r_create = client.post(
            "/api/payments/create",
            headers=_auth_header(tok),
            json={"order_id": order["order_id"]},
        )
        assert r_create.status_code == 503
        assert r_create.json()["error"]["code"] == "PAYMENT_GATEWAY_NOT_CONFIGURED"

        r_wh = client.post(
            "/api/payments/webhook",
            content=b"{}",
            headers={"Content-Type": "application/json"},
        )
        assert r_wh.status_code == 503
        assert r_wh.json()["error"]["code"] == "WEBHOOK_NOT_CONFIGURED"
    finally:
        get_settings.cache_clear()


def test_concurrent_webhook_delivery_is_idempotent(
    client: TestClient, seeded_engine, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok = _make_user_token(client)
    order = _place_test_order(client, tok)
    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok),
        json={"order_id": order["order_id"]},
    ).json()
    raw = json.dumps(
        {
            "event": "order.paid",
            "payload": {
                "order": {
                    "entity": {
                        "id": created["gateway_order_id"],
                        "amount": created["amount_paise"],
                        "currency": "INR",
                    }
                },
                "payment": {
                    "entity": {
                        "id": "pay_conc_wh_001",
                        "order_id": created["gateway_order_id"],
                        "amount": created["amount_paise"],
                        "currency": "INR",
                        "status": "captured",
                    }
                },
            },
        }
    ).encode("utf-8")
    sig = _sign_webhook(raw)

    SessionMaker = sessionmaker(bind=seeded_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    settings = get_settings()

    def _deliver() -> str:
        with SessionMaker() as session:
            ack = payment_service.process_webhook(
                session,
                settings,
                raw_body=raw,
                signature_header=sig,
                event_id_header="evt_conc_wh_001",
            )
            return ack.status

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        statuses = sorted(pool.map(lambda _: _deliver(), range(2)))

    assert statuses == ["duplicate", "processed"]
    events = user_clean_db.scalars(
        select(PaymentWebhookEvent).where(PaymentWebhookEvent.event_id == "evt_conc_wh_001")
    ).all()
    assert len(events) == 1
    p_row = user_clean_db.get(Payment, uuid.UUID(created["payment_id"]))
    assert p_row is not None
    assert p_row.status == "CAPTURED"
    assert p_row.signature_verified is True


def test_cross_user_verify_payment_rejected(
    client: TestClient, user_clean_db: Session, fake_razorpay: FakeRazorpayClient
) -> None:
    tok_a = _make_user_token(client)
    tok_b = _make_user_token(client)
    order = _place_test_order(client, tok_a)
    created = client.post(
        "/api/payments/create",
        headers=_auth_header(tok_a),
        json={"order_id": order["order_id"]},
    ).json()
    sig = compute_payment_signature(
        razorpay_order_id=created["gateway_order_id"],
        razorpay_payment_id="pay_cross_001",
        key_secret=TEST_KEY_SECRET,
    )
    resp = client.post(
        "/api/payments/verify",
        headers=_auth_header(tok_b),
        json={
            "payment_id": created["payment_id"],
            "razorpay_order_id": created["gateway_order_id"],
            "razorpay_payment_id": "pay_cross_001",
            "razorpay_signature": sig,
        },
    )
    assert resp.status_code == 404
