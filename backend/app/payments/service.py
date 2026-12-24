"""Razorpay payment business logic, verification, webhook handling, and state transitions."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.commerce.confirmation import money
from app.commerce.errors import CommerceError
from app.config import Settings
from app.database.models import Order, User, utc_now
from app.payments.models import Payment, PaymentWebhookEvent
from app.payments.razorpay_client import (
    RazorpayClientProtocol,
    build_razorpay_client,
    verify_payment_signature,
    verify_webhook_signature,
)
from app.payments.schemas import (
    CreatePaymentResponse,
    PaymentPrefill,
    PaymentView,
    WebhookAckResponse,
)

logger = logging.getLogger("twiggy.payments")

# Strictly monotonic lifecycle transitions — CAPTURED can NEVER regress to FAILED/PENDING/AUTHORIZED.
ALLOWED_PAYMENT_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"PENDING", "AUTHORIZED", "CAPTURED", "FAILED"}),
    "PENDING": frozenset({"AUTHORIZED", "CAPTURED", "FAILED"}),
    "AUTHORIZED": frozenset({"CAPTURED", "FAILED"}),
    "FAILED": frozenset({"PENDING", "AUTHORIZED", "CAPTURED"}),
    "CAPTURED": frozenset({"REFUNDED"}),
    "REFUNDED": frozenset(),
}

_PAYMENT_RANK_FOR_ORDER: dict[str, int] = {
    "CAPTURED": 5,
    "REFUNDED": 4,
    "AUTHORIZED": 3,
    "PENDING": 2,
    "CREATED": 1,
    "FAILED": 0,
}


def _is_postgres(session: Session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


def inr_to_paise(amount_inr: Decimal) -> int:
    """Exact Decimal INR -> integer paise conversion (never uses floating point)."""
    quantized = money(amount_inr)
    paise = (quantized * Decimal("100")).to_integral_exact()
    value = int(paise)
    if value <= 0:
        raise CommerceError("INVALID_AMOUNT", "Payment amount must be greater than zero.", status_code=400)
    return value


def _can_transition(current: str, target: str) -> bool:
    return current != target and target in ALLOWED_PAYMENT_TRANSITIONS.get(current, frozenset())


def _build_payment_view(payment: Payment, *, order_status: str | None = None) -> PaymentView:
    return PaymentView(
        id=payment.id,
        order_id=payment.order_id,
        gateway=payment.gateway,
        gateway_order_id=payment.gateway_order_id,
        gateway_payment_id=payment.gateway_payment_id,
        amount=money(payment.amount),
        currency=payment.currency,
        status=payment.status,  # type: ignore[arg-type]
        signature_verified=payment.signature_verified,
        failure_reason=payment.failure_reason,
        order_status=order_status,
        created_at=payment.created_at,
        updated_at=payment.updated_at,
    )


def get_primary_payment_for_order(session: Session, order_id: uuid.UUID) -> Payment | None:
    """Return the most authoritative payment for an order (CAPTURED first, else latest)."""
    rows = list(
        session.scalars(
            select(Payment)
            .where(Payment.order_id == order_id)
            .order_by(Payment.created_at.desc())
        ).all()
    )
    if not rows:
        return None
    for row in rows:
        if row.status == "CAPTURED" and row.signature_verified:
            return row
    # Otherwise prefer highest-precedence non-failed attempt, breaking ties by recency.
    return max(rows, key=lambda r: (_PAYMENT_RANK_FOR_ORDER.get(r.status, -1), r.created_at))


def has_verified_captured_payment(session: Session, order_id: uuid.UUID) -> bool:
    """Return True strictly when a signature-verified CAPTURED payment exists for the order."""
    payment = session.scalar(
        select(Payment.id).where(
            Payment.order_id == order_id,
            Payment.status == "CAPTURED",
            Payment.signature_verified.is_(True),
        )
    )
    return payment is not None


def create_payment(
    session: Session,
    user: User,
    settings: Settings,
    *,
    order_id: uuid.UUID,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> CreatePaymentResponse:
    """Create (or safely reuse) a Razorpay test-mode order for an eligible PLACED food order."""
    client = razorpay_client or build_razorpay_client(settings)

    try:
        order_stmt = select(Order).where(Order.id == order_id, Order.user_id == user.id)
        if _is_postgres(session):
            order_stmt = order_stmt.with_for_update()
        order = session.scalar(order_stmt)
        if order is None:
            raise CommerceError("NOT_FOUND", "Order not found", status_code=404)

        if order.status != "PLACED":
            raise CommerceError(
                "INVALID_ORDER_STATE",
                f"Payment cannot be initiated for an order in status '{order.status}'.",
                status_code=409,
                details={"order_status": order.status},
            )

        expected_amount = money(order.total)
        amount_paise = inr_to_paise(expected_amount)
        currency = "INR"

        existing_payments = list(
            session.scalars(
                select(Payment)
                .where(Payment.order_id == order.id)
                .order_by(Payment.created_at.desc())
            ).all()
        )
        for existing in existing_payments:
            if existing.status == "CAPTURED" and existing.signature_verified:
                raise CommerceError(
                    "ORDER_ALREADY_PAID",
                    "This order has already been paid.",
                    status_code=409,
                )
            if existing.status == "REFUNDED":
                raise CommerceError(
                    "INVALID_ORDER_STATE",
                    "Payment for this order was already refunded.",
                    status_code=409,
                )

        # Reuse an active unpaid attempt for identical amount/currency to prevent duplicate orders.
        for existing in existing_payments:
            if (
                existing.status in {"CREATED", "PENDING"}
                and money(existing.amount) == expected_amount
                and existing.currency == currency
            ):
                session.commit()
                return CreatePaymentResponse(
                    payment_id=existing.id,
                    order_id=order.id,
                    gateway=existing.gateway,
                    gateway_order_id=existing.gateway_order_id,
                    key_id=client.key_id,
                    amount=expected_amount,
                    amount_paise=amount_paise,
                    currency=currency,
                    status=existing.status,  # type: ignore[arg-type]
                    prefill=PaymentPrefill(name=user.full_name, email=user.email),
                    reused=True,
                )

        attempt_num = len(existing_payments) + 1
        receipt = f"tg_{str(order.id).replace('-', '')[:24]}_{attempt_num}"
        gw_order = client.create_order(
            amount_paise=amount_paise,
            currency=currency,
            receipt=receipt,
            notes={"order_id": str(order.id), "user_id": str(user.id)},
        )
        if gw_order.amount_paise != amount_paise or gw_order.currency.upper() != currency:
            raise CommerceError(
                "PAYMENT_AMOUNT_MISMATCH",
                "Payment gateway order amount or currency did not match the order total.",
                status_code=502,
            )

        payment = Payment(
            order_id=order.id,
            user_id=user.id,
            gateway="razorpay",
            gateway_order_id=gw_order.id,
            amount=expected_amount,
            currency=currency,
            status="CREATED",
            signature_verified=False,
        )
        session.add(payment)
        session.commit()
        session.refresh(payment)
    except CommerceError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise CommerceError(
            "PAYMENT_CONFLICT",
            "A conflicting payment record already exists for this gateway order.",
            status_code=409,
        ) from exc
    except Exception:
        session.rollback()
        raise

    return CreatePaymentResponse(
        payment_id=payment.id,
        order_id=order.id,
        gateway=payment.gateway,
        gateway_order_id=payment.gateway_order_id,
        key_id=client.key_id,
        amount=money(payment.amount),
        amount_paise=amount_paise,
        currency=payment.currency,
        status=payment.status,  # type: ignore[arg-type]
        prefill=PaymentPrefill(name=user.full_name, email=user.email),
        reused=False,
    )


def verify_payment(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    razorpay_order_id: str,
    razorpay_payment_id: str,
    razorpay_signature: str,
    payment_id: uuid.UUID | None = None,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> PaymentView:
    """Verify Razorpay Checkout HMAC signature, gateway payment details, and capture idempotently."""
    key_secret = (settings.razorpay_key_secret or "").strip()
    if not key_secret:
        raise CommerceError(
            "PAYMENT_GATEWAY_NOT_CONFIGURED",
            "Payment gateway is not configured on this server.",
            status_code=503,
        )

    try:
        stmt = select(Payment).where(
            Payment.gateway_order_id == razorpay_order_id,
            Payment.user_id == user_id,
        )
        if _is_postgres(session):
            stmt = stmt.with_for_update()
        payment = session.scalar(stmt)
        if payment is None:
            raise CommerceError("NOT_FOUND", "Payment record not found", status_code=404)

        if payment_id is not None and payment.id != payment_id:
            raise CommerceError(
                "PAYMENT_CONFLICT",
                "Payment reference does not match the gateway order.",
                status_code=409,
            )

        if not verify_payment_signature(
            razorpay_order_id=razorpay_order_id,
            razorpay_payment_id=razorpay_payment_id,
            razorpay_signature=razorpay_signature,
            key_secret=key_secret,
        ):
            logger.warning(
                "Invalid payment signature rejected: payment_id=%s gateway_order_id=%s",
                payment.id,
                razorpay_order_id,
            )
            raise CommerceError(
                "INVALID_PAYMENT_SIGNATURE",
                "Payment verification failed. Please retry if you were not charged.",
                status_code=400,
            )

        order = session.get(Order, payment.order_id)
        order_status = order.status if order else None

        # Idempotent success for repeated/concurrent verification of the same captured payment.
        if payment.status == "CAPTURED" and payment.signature_verified:
            if payment.gateway_payment_id and payment.gateway_payment_id != razorpay_payment_id:
                raise CommerceError(
                    "PAYMENT_CONFLICT",
                    "This order has already been captured with a different payment transaction.",
                    status_code=409,
                )
            session.commit()
            return _build_payment_view(payment, order_status=order_status)

        if payment.status == "REFUNDED":
            raise CommerceError(
                "INVALID_PAYMENT_STATE",
                "This payment has already been refunded.",
                status_code=409,
            )

        # Ensure this gateway payment ID is not already bound to another Payment row.
        duplicate = session.scalar(
            select(Payment).where(
                Payment.gateway_payment_id == razorpay_payment_id,
                Payment.id != payment.id,
            )
        )
        if duplicate is not None:
            raise CommerceError(
                "PAYMENT_CONFLICT",
                "This gateway payment transaction is already linked to another order.",
                status_code=409,
            )

        # Authoritative check against Razorpay API (verifies amount, currency, order ID, status).
        client = razorpay_client or build_razorpay_client(settings)
        gw_payment = client.fetch_payment(razorpay_payment_id)
        expected_paise = inr_to_paise(payment.amount)

        if gw_payment.order_id and gw_payment.order_id != payment.gateway_order_id:
            raise CommerceError(
                "PAYMENT_ORDER_MISMATCH",
                "Gateway payment does not belong to this payment order.",
                status_code=409,
            )

        if gw_payment.amount_paise != expected_paise or gw_payment.currency.upper() != payment.currency:
            payment.gateway_payment_id = razorpay_payment_id
            if _can_transition(payment.status, "FAILED"):
                payment.status = "FAILED"
            payment.failure_reason = "Payment amount or currency did not match the order total."
            payment.updated_at = utc_now()
            session.commit()
            raise CommerceError(
                "PAYMENT_AMOUNT_MISMATCH",
                "Payment amount or currency did not match the stored order total.",
                status_code=409,
            )

        now = utc_now()
        payment.gateway_payment_id = razorpay_payment_id
        payment.signature_verified = True
        payment.failure_reason = None

        if gw_payment.status == "captured":
            if _can_transition(payment.status, "CAPTURED"):
                payment.status = "CAPTURED"
        elif gw_payment.status == "authorized":
            if _can_transition(payment.status, "AUTHORIZED"):
                payment.status = "AUTHORIZED"
        elif gw_payment.status == "failed":
            if _can_transition(payment.status, "FAILED"):
                payment.status = "FAILED"
                payment.failure_reason = (
                    gw_payment.error_description or "Payment failed at the gateway."
                )
        else:
            if _can_transition(payment.status, "PENDING"):
                payment.status = "PENDING"

        payment.updated_at = now
        session.commit()
        session.refresh(payment)
        return _build_payment_view(payment, order_status=order_status)
    except CommerceError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise CommerceError(
            "PAYMENT_CONFLICT",
            "Payment transaction was already processed.",
            status_code=409,
        ) from exc
    except Exception:
        session.rollback()
        raise


def get_payment(
    session: Session,
    user_id: uuid.UUID,
    payment_id: uuid.UUID,
) -> PaymentView:
    """Return payment details belonging strictly to the authenticated user."""
    payment = session.scalar(
        select(Payment).where(Payment.id == payment_id, Payment.user_id == user_id)
    )
    if payment is None:
        raise CommerceError("NOT_FOUND", "Payment not found", status_code=404)
    order = session.get(Order, payment.order_id)
    return _build_payment_view(payment, order_status=order.status if order else None)


def _extract_webhook_entities(payload: dict[str, Any]) -> tuple[str | None, str | None, int | None, str | None, str | None]:
    """Extract (gateway_order_id, gateway_payment_id, amount_paise, currency, error_desc)."""
    inner = payload.get("payload") or {}
    payment_entity = (inner.get("payment") or {}).get("entity") or {}
    order_entity = (inner.get("order") or {}).get("entity") or {}
    refund_entity = (inner.get("refund") or {}).get("entity") or {}

    gw_order_id = payment_entity.get("order_id") or order_entity.get("id")
    gw_payment_id = payment_entity.get("id") or refund_entity.get("payment_id")
    amount_raw = payment_entity.get("amount") or order_entity.get("amount")
    amount_paise = int(amount_raw) if amount_raw is not None else None
    currency_raw = payment_entity.get("currency") or order_entity.get("currency")
    currency = str(currency_raw).upper() if currency_raw else None
    err_desc = payment_entity.get("error_description")
    return (
        str(gw_order_id) if gw_order_id else None,
        str(gw_payment_id) if gw_payment_id else None,
        amount_paise,
        currency,
        str(err_desc)[:240] if err_desc else None,
    )


def process_webhook(
    session: Session,
    settings: Settings,
    *,
    raw_body: bytes,
    signature_header: str | None,
    event_id_header: str | None,
) -> WebhookAckResponse:
    """Verify raw webhook HMAC signature and apply payment state changes idempotently."""
    webhook_secret = (settings.razorpay_webhook_secret or "").strip()
    if not webhook_secret:
        raise CommerceError(
            "WEBHOOK_NOT_CONFIGURED",
            "Webhook verification secret is not configured on this server.",
            status_code=503,
        )

    if not signature_header or not verify_webhook_signature(
        raw_body=raw_body,
        webhook_signature=signature_header,
        webhook_secret=webhook_secret,
    ):
        logger.warning("Rejected webhook with missing or invalid signature")
        raise CommerceError(
            "INVALID_WEBHOOK_SIGNATURE",
            "Invalid webhook signature.",
            status_code=401,
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Payload must be a JSON object")
    except Exception as exc:
        raise CommerceError(
            "INVALID_WEBHOOK_PAYLOAD",
            "Webhook payload must be valid JSON.",
            status_code=400,
        ) from exc

    event_type = str(payload.get("event") or "").strip()
    if not event_type:
        raise CommerceError(
            "INVALID_WEBHOOK_PAYLOAD",
            "Webhook event name is missing.",
            status_code=400,
        )

    event_id = (
        event_id_header.strip()[:128]
        if (event_id_header and event_id_header.strip())
        else hashlib.sha256(raw_body).hexdigest()
    )

    try:
        # Fast idempotency check before mutating any state.
        already = session.scalar(
            select(PaymentWebhookEvent.id).where(PaymentWebhookEvent.event_id == event_id)
        )
        if already is not None:
            return WebhookAckResponse(status="duplicate", event_id=event_id, event_type=event_type)

        gw_order_id, gw_payment_id, amount_paise, currency, err_desc = _extract_webhook_entities(
            payload
        )

        # Register the webhook event first (unique index protects against concurrent duplicates).
        event_row = PaymentWebhookEvent(
            event_id=event_id,
            event_type=event_type,
            gateway_order_id=gw_order_id,
            gateway_payment_id=gw_payment_id,
        )
        session.add(event_row)
        session.flush()

        payment: Payment | None = None
        if gw_order_id:
            stmt = select(Payment).where(Payment.gateway_order_id == gw_order_id)
            if _is_postgres(session):
                stmt = stmt.with_for_update()
            payment = session.scalar(stmt)
        if payment is None and gw_payment_id:
            stmt = select(Payment).where(Payment.gateway_payment_id == gw_payment_id)
            if _is_postgres(session):
                stmt = stmt.with_for_update()
            payment = session.scalar(stmt)

        if payment is None:
            session.commit()
            return WebhookAckResponse(status="ignored", event_id=event_id, event_type=event_type)

        event_row.payment_id = payment.id
        now = utc_now()

        if event_type in {"payment.captured", "order.paid"}:
            expected_paise = inr_to_paise(payment.amount)
            if (amount_paise is not None and amount_paise != expected_paise) or (
                currency is not None and currency != payment.currency
            ):
                logger.warning(
                    "Webhook amount/currency mismatch ignored: event_id=%s payment_id=%s",
                    event_id,
                    payment.id,
                )
                session.commit()
                return WebhookAckResponse(
                    status="ignored",
                    event_id=event_id,
                    event_type=event_type,
                    payment_status=payment.status,  # type: ignore[arg-type]
                )
            if gw_payment_id and payment.gateway_payment_id is None:
                payment.gateway_payment_id = gw_payment_id
            if _can_transition(payment.status, "CAPTURED"):
                payment.status = "CAPTURED"
                payment.signature_verified = True
                payment.failure_reason = None
                payment.updated_at = now
        elif event_type == "payment.authorized":
            if gw_payment_id and payment.gateway_payment_id is None:
                payment.gateway_payment_id = gw_payment_id
            if _can_transition(payment.status, "AUTHORIZED"):
                payment.status = "AUTHORIZED"
                payment.signature_verified = True
                payment.updated_at = now
        elif event_type == "payment.failed":
            # Out-of-order safety: never regress CAPTURED or REFUNDED to FAILED.
            if _can_transition(payment.status, "FAILED"):
                if gw_payment_id and payment.gateway_payment_id is None:
                    payment.gateway_payment_id = gw_payment_id
                payment.status = "FAILED"
                payment.failure_reason = err_desc or "Payment failed."
                payment.updated_at = now
        elif event_type == "refund.processed":
            if _can_transition(payment.status, "REFUNDED"):
                payment.status = "REFUNDED"
                payment.updated_at = now
        else:
            session.commit()
            return WebhookAckResponse(
                status="ignored",
                event_id=event_id,
                event_type=event_type,
                payment_status=payment.status,  # type: ignore[arg-type]
            )

        session.commit()
        return WebhookAckResponse(
            status="processed",
            event_id=event_id,
            event_type=event_type,
            payment_status=payment.status,  # type: ignore[arg-type]
        )
    except IntegrityError:
        session.rollback()
        return WebhookAckResponse(status="duplicate", event_id=event_id, event_type=event_type)
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
