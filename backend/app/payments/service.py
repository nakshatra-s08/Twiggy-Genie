"""Razorpay payment business logic, concurrency-safe reconciliation, webhooks, and durable refunds.

Canonical PostgreSQL lock order (enforced across orders & payments to eliminate races/deadlocks):
    Order (FOR UPDATE) -> Payment(s) ordered by (created_at, id) (FOR UPDATE) -> Refund (FOR UPDATE)
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.commerce.confirmation import ensure_utc, money
from app.commerce.errors import CommerceError
from app.config import Settings
from app.database.models import Order, User, utc_now
from app.payments.models import Payment, PaymentWebhookEvent, Refund, RefundAuditLog
from app.payments.razorpay_client import (
    GatewayPayment,
    GatewayRefund,
    RazorpayClientProtocol,
    build_razorpay_client,
    verify_payment_signature,
    verify_webhook_signature,
)
from app.payments.schemas import (
    CreatePaymentResponse,
    PaymentPrefill,
    PaymentView,
    RefundView,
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

# Strictly monotonic refund lifecycle — COMPLETED never regresses.
ALLOWED_REFUND_TRANSITIONS: dict[str, frozenset[str]] = {
    "PENDING": frozenset({"PROCESSING", "COMPLETED", "FAILED"}),
    "PROCESSING": frozenset({"COMPLETED", "FAILED"}),
    "FAILED": frozenset({"PENDING", "PROCESSING", "COMPLETED"}),
    "COMPLETED": frozenset(),
}

_PAYMENT_RANK_FOR_ORDER: dict[str, int] = {
    "CAPTURED": 5,
    "REFUNDED": 4,
    "AUTHORIZED": 3,
    "PENDING": 2,
    "CREATED": 1,
    "FAILED": 0,
}

DEFAULT_REFUND_MAX_ATTEMPTS = 5
DEFAULT_REFUND_LEASE_SECONDS = 60


def _is_postgres(session: Session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


def _refund_receipt(refund_id: uuid.UUID) -> str:
    return f"tg_rf_{str(refund_id).replace('-', '')[:28]}"


def inr_to_paise(amount_inr: Decimal) -> int:
    """Exact Decimal INR -> integer paise conversion (never uses floating point)."""
    quantized = money(amount_inr)
    paise = (quantized * Decimal("100")).to_integral_exact()
    value = int(paise)
    if value < 100:
        raise CommerceError(
            "INVALID_AMOUNT",
            "Payment amount must be at least ₹1.00 (100 paise).",
            status_code=400,
        )
    return value


def _can_transition(current: str, target: str) -> bool:
    return current != target and target in ALLOWED_PAYMENT_TRANSITIONS.get(current, frozenset())


def _can_transition_refund(current: str, target: str) -> bool:
    return current != target and target in ALLOWED_REFUND_TRANSITIONS.get(current, frozenset())


def _record_refund_audit(
    session: Session,
    *,
    refund_id: uuid.UUID,
    from_status: str | None,
    to_status: str,
    actor: str,
    reason: str | None = None,
    error_code: str | None = None,
) -> None:
    session.add(
        RefundAuditLog(
            refund_id=refund_id,
            from_status=from_status,
            to_status=to_status,
            actor=actor[:64],
            reason=(reason.strip()[:300] if reason and reason.strip() else None),
            error_code=(error_code[:64] if error_code else None),
        )
    )


def _lock_order(
    session: Session, order_id: uuid.UUID, *, user_id: uuid.UUID | None = None
) -> Order | None:
    stmt = select(Order).where(Order.id == order_id)
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    if _is_postgres(session):
        stmt = stmt.with_for_update()
    return session.scalar(stmt)


def _lock_order_payments(session: Session, order_id: uuid.UUID) -> list[Payment]:
    stmt = (
        select(Payment)
        .where(Payment.order_id == order_id)
        .order_by(Payment.created_at.asc(), Payment.id.asc())
    )
    if _is_postgres(session):
        stmt = stmt.with_for_update()
    return list(session.scalars(stmt).all())


def _build_refund_view(refund: Refund) -> RefundView:
    return RefundView(
        id=refund.id,
        payment_id=refund.payment_id,
        order_id=refund.order_id,
        gateway=refund.gateway,
        gateway_refund_id=refund.gateway_refund_id,
        amount=money(refund.amount),
        currency=refund.currency,
        status=refund.status,  # type: ignore[arg-type]
        reason=refund.reason,
        failure_reason=refund.failure_reason,
        initiated_by=refund.initiated_by,
        attempt_count=refund.attempt_count,
        next_retry_at=refund.next_retry_at,
        last_attempt_at=refund.last_attempt_at,
        created_at=refund.created_at,
        updated_at=refund.updated_at,
        completed_at=refund.completed_at,
    )


def get_latest_refund_for_payment(session: Session, payment_id: uuid.UUID) -> Refund | None:
    return session.scalar(
        select(Refund)
        .where(Refund.payment_id == payment_id)
        .order_by(Refund.created_at.desc(), Refund.id.desc())
    )


def get_latest_refund_for_order(session: Session, order_id: uuid.UUID) -> Refund | None:
    return session.scalar(
        select(Refund)
        .where(Refund.order_id == order_id)
        .order_by(Refund.created_at.desc(), Refund.id.desc())
    )


def _build_payment_view(
    payment: Payment,
    *,
    order_status: str | None = None,
    refund: Refund | None = None,
) -> PaymentView:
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
        refund_id=refund.id if refund else None,
        refund_status=refund.status if refund else None,  # type: ignore[arg-type]
        refund_amount=money(refund.amount) if refund else None,
        refund_failure_reason=refund.failure_reason if refund else None,
        created_at=payment.created_at,
        updated_at=payment.updated_at,
    )


def get_primary_payment_for_order(session: Session, order_id: uuid.UUID) -> Payment | None:
    """Return the most authoritative payment for an order (verified CAPTURED matching total first)."""
    rows = list(
        session.scalars(
            select(Payment)
            .where(Payment.order_id == order_id)
            .order_by(Payment.created_at.asc(), Payment.id.asc())
        ).all()
    )
    if not rows:
        return None
    for row in rows:
        if row.status == "CAPTURED" and row.signature_verified:
            return row
    return max(rows, key=lambda r: (_PAYMENT_RANK_FOR_ORDER.get(r.status, -1), r.created_at))


def has_verified_captured_payment(session: Session, order_id: uuid.UUID) -> bool:
    """Return True strictly when a signature-verified CAPTURED payment matches order total/currency."""
    order = session.get(Order, order_id)
    if order is None:
        return False
    expected_amount = money(order.total)
    payment = session.scalar(
        select(Payment.id).where(
            Payment.order_id == order_id,
            Payment.status == "CAPTURED",
            Payment.signature_verified.is_(True),
            Payment.amount == expected_amount,
            Payment.currency == "INR",
        )
    )
    return payment is not None


def _upsert_refund_obligation(
    session: Session,
    *,
    order: Order,
    payment: Payment,
    reason: str | None,
    initiated_by: str,
    actor: str,
) -> tuple[Refund, bool]:
    """Create (or return existing) unique Refund row for a captured Payment inside caller's tx."""
    idem_key = f"refund_{payment.id}"
    existing = session.scalar(
        select(Refund).where(
            or_(Refund.payment_id == payment.id, Refund.idempotency_key == idem_key)
        )
    )
    if existing is not None:
        return existing, False

    refund = Refund(
        payment_id=payment.id,
        order_id=order.id,
        user_id=payment.user_id,
        idempotency_key=idem_key,
        gateway=payment.gateway,
        amount=money(payment.amount),
        currency=payment.currency,
        reason=(reason.strip()[:300] if reason and reason.strip() else None),
        status="PENDING",
        initiated_by=initiated_by,
        attempt_count=0,
    )
    session.add(refund)
    session.flush()
    _record_refund_audit(
        session,
        refund_id=refund.id,
        from_status=None,
        to_status="PENDING",
        actor=actor,
        reason=refund.reason,
    )
    return refund, True


def ensure_refund_obligations_for_order(
    session: Session,
    *,
    order: Order,
    payments: list[Payment] | None = None,
    reason: str | None = None,
    initiated_by: str = "customer_cancel",
    actor: str = "system",
) -> list[uuid.UUID]:
    """Enforce financial refund invariants across ALL captured payment attempts for an order.

    Caller MUST hold canonical locks (Order -> Payment(s)) inside an open transaction.
    - Terminal negative order (CANCELLED / REJECTED): EVERY verified CAPTURED payment gets a
      unique PENDING refund obligation.
    - Active order: retain captured attempts up to order.total (earliest first); EVERY excess
      or duplicate captured attempt gets a unique PENDING refund obligation
      (initiated_by='overpayment_duplicate_capture').

    Returns list of Refund IDs that are still PENDING (newly created or awaiting dispatch).
    """
    all_payments = (
        payments if payments is not None else _lock_order_payments(session, order.id)
    )
    captured = [
        p
        for p in all_payments
        if p.status == "CAPTURED" and p.signature_verified and p.gateway_payment_id
    ]
    if not captured:
        return []

    is_terminal_neg = order.status in {"CANCELLED", "REJECTED"}
    pending_ids: list[uuid.UUID] = []

    if is_terminal_neg:
        for p in captured:
            refund, created = _upsert_refund_obligation(
                session,
                order=order,
                payment=p,
                reason=reason,
                initiated_by=initiated_by,
                actor=actor,
            )
            if created or refund.status == "PENDING":
                pending_ids.append(refund.id)
    else:
        max_allowed_paise = inr_to_paise(order.total)
        retained_paise = 0
        for p in captured:
            p_paise = inr_to_paise(p.amount)
            # Retain the earliest verified payment fitting within order.total (and count
            # already-retained REFUNDED? No — only currently CAPTURED payments retain value).
            if retained_paise + p_paise <= max_allowed_paise:
                retained_paise += p_paise
                continue
            refund, created = _upsert_refund_obligation(
                session,
                order=order,
                payment=p,
                reason=reason or "Duplicate or excess payment capture for the same order",
                initiated_by="overpayment_duplicate_capture",
                actor=actor,
            )
            if created or refund.status == "PENDING":
                pending_ids.append(refund.id)

    return pending_ids


def record_pending_refund_if_captured(
    session: Session,
    *,
    order: Order,
    reason: str | None,
    initiated_by: str,
) -> Refund | None:
    """Backwards-compatible wrapper creating refund obligations for ALL captured attempts."""
    payments = _lock_order_payments(session, order.id)
    ids = ensure_refund_obligations_for_order(
        session,
        order=order,
        payments=payments,
        reason=reason,
        initiated_by=initiated_by,
        actor=initiated_by,
    )
    if not ids:
        return None
    return session.get(Refund, ids[0])


def _reconcile_attempt_with_gateway(
    client: RazorpayClientProtocol,
    attempt: Payment,
) -> GatewayPayment | None:
    """Best-effort check whether an unresolved local attempt actually captured at Razorpay."""
    try:
        if attempt.gateway_payment_id:
            gw_pay = client.fetch_payment(attempt.gateway_payment_id)
            return gw_pay
        fetch_order_payments = getattr(client, "fetch_order_payments", None)
        if callable(fetch_order_payments):
            items = fetch_order_payments(attempt.gateway_order_id)
            for item in items:
                if item.status == "captured":
                    return item
            for item in items:
                if item.status == "authorized":
                    return item
    except CommerceError as exc:
        logger.warning(
            "Payment reconciliation lookup failed: payment_id=%s code=%s",
            attempt.id,
            exc.code,
        )
    except Exception as exc:
        logger.warning(
            "Payment reconciliation unexpected error: payment_id=%s exc=%s",
            attempt.id,
            type(exc).__name__,
        )
    return None


def create_payment(
    session: Session,
    user: User,
    settings: Settings,
    *,
    order_id: uuid.UUID,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> CreatePaymentResponse:
    """Create (or safely reuse) a Razorpay order after reconciling prior unresolved attempts."""
    client = razorpay_client or build_razorpay_client(settings)

    # Snapshot unresolved attempts outside the write lock to avoid holding locks during HTTP I/O.
    snapshot_order = session.scalar(
        select(Order).where(Order.id == order_id, Order.user_id == user.id)
    )
    if snapshot_order is None:
        raise CommerceError("NOT_FOUND", "Order not found", status_code=404)
    if snapshot_order.status != "PLACED":
        raise CommerceError(
            "INVALID_ORDER_STATE",
            f"Payment cannot be initiated for an order in status '{snapshot_order.status}'.",
            status_code=409,
            details={"order_status": snapshot_order.status},
        )
    prior_attempts = list(
        session.scalars(
            select(Payment)
            .where(
                Payment.order_id == order_id,
                Payment.status.in_(("CREATED", "PENDING", "AUTHORIZED", "FAILED")),
            )
            .order_by(Payment.created_at.asc(), Payment.id.asc())
        ).all()
    )
    reconciled_results: list[tuple[uuid.UUID, GatewayPayment]] = []
    for attempt in prior_attempts:
        gw_pay = _reconcile_attempt_with_gateway(client, attempt)
        if gw_pay is not None:
            reconciled_results.append((attempt.id, gw_pay))

    pending_refund_ids: list[uuid.UUID] = []
    already_paid_error = False
    try:
        # Canonical lock order: Order -> Payment(s)
        order = _lock_order(session, order_id, user_id=user.id)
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

        existing_payments = _lock_order_payments(session, order.id)
        by_id = {p.id: p for p in existing_payments}
        now = utc_now()

        # Apply any authoritative gateway captures discovered during pre-check reconciliation.
        for att_id, gw_pay in reconciled_results:
            p = by_id.get(att_id)
            if p is None:
                continue
            if (
                gw_pay.order_id
                and gw_pay.order_id != p.gateway_order_id
            ):
                continue
            if (
                gw_pay.amount_paise != inr_to_paise(p.amount)
                or gw_pay.currency.upper() != p.currency
            ):
                continue
            # Ensure gateway_payment_id isn't bound to another payment row.
            dup = session.scalar(
                select(Payment.id).where(
                    Payment.gateway_payment_id == gw_pay.id,
                    Payment.id != p.id,
                )
            )
            if dup is not None:
                continue
            if gw_pay.status == "captured" and _can_transition(p.status, "CAPTURED"):
                p.gateway_payment_id = gw_pay.id
                p.status = "CAPTURED"
                p.signature_verified = True
                p.failure_reason = None
                p.updated_at = now
            elif gw_pay.status == "authorized" and _can_transition(p.status, "AUTHORIZED"):
                p.gateway_payment_id = gw_pay.id
                p.status = "AUTHORIZED"
                p.signature_verified = True
                p.updated_at = now

        # Reconcile any excess/duplicate captures before checking whether a new attempt is allowed.
        pending_refund_ids = ensure_refund_obligations_for_order(
            session,
            order=order,
            payments=existing_payments,
            reason="Duplicate payment capture discovered during payment reconciliation",
            initiated_by="overpayment_duplicate_capture",
            actor="create_payment_reconcile",
        )

        for existing in existing_payments:
            if existing.status == "CAPTURED" and existing.signature_verified:
                already_paid_error = True
                break
            if existing.status == "REFUNDED":
                raise CommerceError(
                    "INVALID_ORDER_STATE",
                    "Payment for this order was already refunded.",
                    status_code=409,
                )

        if already_paid_error:
            session.commit()
        else:
            # Reuse an active unpaid attempt for identical amount/currency to prevent duplicate orders.
            for existing in reversed(existing_payments):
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

    for rid in pending_refund_ids:
        dispatch_pending_refund(
            session, rid, settings, razorpay_client=razorpay_client, worker_id="create_reconcile"
        )

    if already_paid_error:
        raise CommerceError(
            "ORDER_ALREADY_PAID",
            "This order has already been paid.",
            status_code=409,
        )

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
    """Verify Razorpay signature, fetch gateway payment, lock Order->Payment, and reconcile refunds."""
    key_secret = (settings.razorpay_key_secret or "").strip()
    if not key_secret:
        raise CommerceError(
            "PAYMENT_GATEWAY_NOT_CONFIGURED",
            "Payment gateway is not configured on this server.",
            status_code=503,
        )

    # Unlocked lookup to resolve order_id and validate signature before HTTP call & row locks.
    lookup = session.scalar(
        select(Payment).where(
            Payment.gateway_order_id == razorpay_order_id,
            Payment.user_id == user_id,
        )
    )
    if lookup is None:
        raise CommerceError("NOT_FOUND", "Payment record not found", status_code=404)
    if payment_id is not None and lookup.id != payment_id:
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
            lookup.id,
            razorpay_order_id,
        )
        raise CommerceError(
            "INVALID_PAYMENT_SIGNATURE",
            "Payment verification failed. Please retry if you were not charged.",
            status_code=400,
        )

    # Fast idempotent return if already verified/captured with the exact same transaction.
    if lookup.status == "CAPTURED" and lookup.signature_verified:
        if lookup.gateway_payment_id and lookup.gateway_payment_id != razorpay_payment_id:
            raise CommerceError(
                "PAYMENT_CONFLICT",
                "This order has already been captured with a different payment transaction.",
                status_code=409,
            )
        order_ro = session.get(Order, lookup.order_id)
        refund_ro = get_latest_refund_for_payment(session, lookup.id)
        return _build_payment_view(
            lookup, order_status=order_ro.status if order_ro else None, refund=refund_ro
        )

    if lookup.status == "REFUNDED":
        raise CommerceError(
            "INVALID_PAYMENT_STATE",
            "This payment has already been refunded.",
            status_code=409,
        )

    # Authoritative check against Razorpay API OUTSIDE DB locks.
    client = razorpay_client or build_razorpay_client(settings)
    gw_payment = client.fetch_payment(razorpay_payment_id)

    order_id = lookup.order_id
    target_payment_id = lookup.id
    pending_refund_ids: list[uuid.UUID] = []
    order_status: str | None = None

    try:
        # Canonical lock order: Order -> Payment(s) ordered by (created_at, id)
        order = _lock_order(session, order_id, user_id=user_id)
        if order is None:
            raise CommerceError("NOT_FOUND", "Associated order not found", status_code=404)
        order_status = order.status
        all_payments = _lock_order_payments(session, order_id)
        payment = next((p for p in all_payments if p.id == target_payment_id), None)
        if payment is None:
            raise CommerceError("NOT_FOUND", "Payment record not found", status_code=404)

        if payment.status == "CAPTURED" and payment.signature_verified:
            if payment.gateway_payment_id and payment.gateway_payment_id != razorpay_payment_id:
                raise CommerceError(
                    "PAYMENT_CONFLICT",
                    "This order has already been captured with a different payment transaction.",
                    status_code=409,
                )
            refund_ro = get_latest_refund_for_payment(session, payment.id)
            session.commit()
            return _build_payment_view(payment, order_status=order_status, refund=refund_ro)

        if payment.status == "REFUNDED":
            raise CommerceError(
                "INVALID_PAYMENT_STATE",
                "This payment has already been refunded.",
                status_code=409,
            )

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

        # Atomic invariant: if captured on a CANCELLED/REJECTED order OR duplicate capture,
        # persist durable PENDING refund obligation(s) inside THIS transaction before commit.
        if payment.status == "CAPTURED":
            pending_refund_ids = ensure_refund_obligations_for_order(
                session,
                order=order,
                payments=all_payments,
                reason=(
                    f"Late payment capture after order {order.status}"
                    if order.status in {"CANCELLED", "REJECTED"}
                    else "Duplicate or excess payment capture"
                ),
                initiated_by=(
                    "late_capture_after_cancel"
                    if order.status in {"CANCELLED", "REJECTED"}
                    else "overpayment_duplicate_capture"
                ),
                actor="verify_payment",
            )

        session.commit()
        session.refresh(payment)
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

    # Dispatch any durable refund obligations strictly post-commit (failures remain recoverable).
    for rid in pending_refund_ids:
        dispatch_pending_refund(
            session, rid, settings, razorpay_client=razorpay_client, worker_id="verify_payment"
        )

    refund = get_latest_refund_for_payment(session, payment.id)
    return _build_payment_view(payment, order_status=order_status, refund=refund)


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
    refund = get_latest_refund_for_payment(session, payment.id)
    return _build_payment_view(payment, order_status=order.status if order else None, refund=refund)


def _match_gateway_refund(
    refund: Refund, candidates: list[GatewayRefund], *, expected_receipt: str
) -> GatewayRefund | None:
    for item in candidates:
        if refund.gateway_refund_id and item.id == refund.gateway_refund_id:
            return item
    for item in candidates:
        if item.receipt and item.receipt == expected_receipt:
            return item
        if item.notes and item.notes.get("idempotency_key") == refund.idempotency_key:
            return item
    return None


def _apply_authoritative_gateway_refund(
    session: Session,
    *,
    refund: Refund,
    payment: Payment,
    gw_refund: GatewayRefund,
    actor: str,
) -> None:
    """Validate and apply an authoritative GatewayRefund to Refund (and Payment if processed)."""
    expected_paise = inr_to_paise(refund.amount)
    if gw_refund.amount_paise != expected_paise or gw_refund.currency.upper() != refund.currency:
        raise CommerceError(
            "REFUND_AMOUNT_MISMATCH",
            "Gateway refund amount or currency did not match the captured payment.",
            status_code=502,
        )
    if gw_refund.payment_id and gw_refund.payment_id != payment.gateway_payment_id:
        raise CommerceError(
            "REFUND_PAYMENT_MISMATCH",
            "Gateway refund payment ID did not match the captured payment.",
            status_code=502,
        )

    now = utc_now()
    prev_status = refund.status
    refund.gateway_refund_id = gw_refund.id
    refund.failure_reason = None

    if gw_refund.status == "processed":
        if _can_transition_refund(refund.status, "COMPLETED"):
            refund.status = "COMPLETED"
            refund.completed_at = now
            _record_refund_audit(
                session,
                refund_id=refund.id,
                from_status=prev_status,
                to_status="COMPLETED",
                actor=actor,
                reason="Confirmed processed via authoritative gateway reconciliation",
            )
        if _can_transition(payment.status, "REFUNDED"):
            payment.status = "REFUNDED"
            payment.updated_at = now
    elif gw_refund.status == "failed":
        if _can_transition_refund(refund.status, "FAILED"):
            refund.status = "FAILED"
            refund.failure_reason = "Payment gateway reported the refund failed."
            _record_refund_audit(
                session,
                refund_id=refund.id,
                from_status=prev_status,
                to_status="FAILED",
                actor=actor,
                reason=refund.failure_reason,
                error_code="GATEWAY_REFUND_FAILED",
            )
    else:
        if _can_transition_refund(refund.status, "PROCESSING"):
            refund.status = "PROCESSING"
            _record_refund_audit(
                session,
                refund_id=refund.id,
                from_status=prev_status,
                to_status="PROCESSING",
                actor=actor,
                reason="Accepted by gateway; awaiting final settlement",
            )
    refund.updated_at = now


def dispatch_pending_refund(
    session: Session,
    refund_id: uuid.UUID,
    settings: Settings,
    *,
    razorpay_client: RazorpayClientProtocol | None = None,
    worker_id: str = "inline",
    force: bool = False,
    max_attempts: int = DEFAULT_REFUND_MAX_ATTEMPTS,
    lease_seconds: int = DEFAULT_REFUND_LEASE_SECONDS,
) -> Refund | None:
    """Lease-locked, reconcile-before-retry refund dispatch outside long DB locks.

    CRITICAL:
    1. Acquires a DB lease (``locked_until``, ``locked_by``) so concurrent workers cannot
       dispatch the same refund simultaneously; expired leases recover crashed workers.
    2. Whenever ``gateway_refund_id`` is known OR ``attempt_count > 0``, reconciles with
       Razorpay BEFORE calling ``create_refund`` to prevent duplicate refunds after timeouts.
    3. ``create_refund`` acceptance transitions ``Refund -> PROCESSING`` (never ``COMPLETED``).
       Only verified ``refund.processed`` webhook OR authoritative ``fetch_refund`` /
       ``fetch_payment_refunds`` returning ``status == "processed"`` completes the refund.
    """
    now = utc_now()

    # Step 1: Acquire short atomic DB lease.
    stmt = select(Refund).where(Refund.id == refund_id)
    if _is_postgres(session):
        stmt = stmt.with_for_update(skip_locked=True)
    refund = session.scalar(stmt)
    if refund is None:
        return None
    if refund.status == "COMPLETED":
        return refund
    if refund.locked_until is not None and ensure_utc(refund.locked_until) > now:
        # Another active worker owns the lease.
        return refund
    if not force:
        if refund.status in {"PENDING", "FAILED"}:
            if refund.attempt_count >= max_attempts:
                return refund
            if refund.next_retry_at is not None and ensure_utc(refund.next_retry_at) > now:
                return refund
        elif refund.status == "PROCESSING":
            # Only re-check PROCESSING rows when their retry/reconcile window is due.
            if refund.next_retry_at is not None and ensure_utc(refund.next_retry_at) > now:
                return refund

    payment = session.get(Payment, refund.payment_id)
    if payment is None or not payment.gateway_payment_id:
        prev = refund.status
        refund.status = "FAILED"
        refund.failure_reason = "Associated captured gateway payment ID is missing."
        refund.updated_at = now
        _record_refund_audit(
            session,
            refund_id=refund.id,
            from_status=prev,
            to_status="FAILED",
            actor=worker_id,
            reason=refund.failure_reason,
            error_code="MISSING_GATEWAY_PAYMENT_ID",
        )
        session.commit()
        return refund

    # Claim lease and commit BEFORE performing external HTTP I/O.
    need_reconcile_first = bool(refund.gateway_refund_id or refund.attempt_count > 0 or refund.status == "PROCESSING")
    expected_receipt = _refund_receipt(refund.id)
    gw_payment_id = payment.gateway_payment_id
    refund_amount = money(refund.amount)
    refund_currency = refund.currency
    refund_idem_key = refund.idempotency_key
    refund_order_id = refund.order_id
    known_gw_refund_id = refund.gateway_refund_id

    refund.locked_until = now + timedelta(seconds=lease_seconds)
    refund.locked_by = worker_id[:64]
    refund.last_attempt_at = now
    refund.attempt_count += 1
    refund.updated_at = now
    attempt_num = refund.attempt_count
    session.commit()

    # Step 2: Execute external gateway calls strictly outside DB locks.
    gw_refund: GatewayRefund | None = None
    reconciled_authoritatively = False
    dispatch_error: tuple[str, str] | None = None

    try:
        client = razorpay_client or build_razorpay_client(settings)
        if need_reconcile_first:
            candidates: list[GatewayRefund] = []
            if known_gw_refund_id:
                try:
                    candidates.append(client.fetch_refund(gw_payment_id, known_gw_refund_id))
                except CommerceError:
                    pass
            if not candidates:
                fetch_list = getattr(client, "fetch_payment_refunds", None)
                if callable(fetch_list):
                    try:
                        candidates.extend(fetch_list(gw_payment_id))
                    except CommerceError as exc:
                        # Ambiguous state: do NOT blindly call create_refund when reconciliation failed!
                        raise CommerceError(
                            "REFUND_RECONCILE_FAILED",
                            f"Could not reconcile prior refund attempt before retrying ({exc.code}).",
                            status_code=502,
                        ) from exc
            matched = _match_gateway_refund(
                refund, candidates, expected_receipt=expected_receipt
            )
            if matched is not None:
                gw_refund = matched
                reconciled_authoritatively = True

        if gw_refund is None:
            if refund.status == "PROCESSING":
                # Already marked PROCESSING without a confirmed match; leave for manual/webhook check.
                dispatch_error = (
                    "REFUND_RECONCILE_PENDING",
                    "Refund is marked PROCESSING and not yet confirmed by the gateway.",
                )
            else:
                amount_paise = inr_to_paise(refund_amount)
                gw_refund = client.create_refund(
                    payment_id=gw_payment_id,
                    amount_paise=amount_paise,
                    receipt=expected_receipt,
                    notes={
                        "order_id": str(refund_order_id),
                        "payment_id": str(payment.id),
                        "idempotency_key": refund_idem_key,
                    },
                )
    except CommerceError as exc:
        dispatch_error = (exc.code, exc.message[:300])
        logger.warning(
            "Refund dispatch failed: refund_id=%s payment_id=%s code=%s attempt=%s",
            refund_id,
            payment.id,
            exc.code,
            attempt_num,
        )
    except Exception as exc:
        dispatch_error = (type(exc).__name__, "Refund request could not be completed. Please retry.")
        logger.warning(
            "Refund dispatch unexpected error: refund_id=%s exc=%s attempt=%s",
            refund_id,
            type(exc).__name__,
            attempt_num,
        )

    # Step 3: Re-lock canonical Order -> Payment -> Refund and persist result.
    order_locked = _lock_order(session, refund_order_id)
    if order_locked is not None:
        _lock_order_payments(session, order_locked.id)
    r_stmt = select(Refund).where(Refund.id == refund_id)
    if _is_postgres(session):
        r_stmt = r_stmt.with_for_update()
    refund = session.scalar(r_stmt)
    if refund is None:
        session.rollback()
        return None
    payment = session.get(Payment, refund.payment_id)
    assert payment is not None

    # Release lease unconditionally.
    done_now = utc_now()
    refund.locked_until = None
    refund.locked_by = None

    if refund.status == "COMPLETED":
        refund.next_retry_at = None
        refund.updated_at = done_now
        session.commit()
        return refund

    if gw_refund is not None and dispatch_error is None:
        try:
            if reconciled_authoritatively:
                _apply_authoritative_gateway_refund(
                    session,
                    refund=refund,
                    payment=payment,
                    gw_refund=gw_refund,
                    actor=worker_id,
                )
                refund.next_retry_at = (
                    None
                    if refund.status == "COMPLETED"
                    else done_now + timedelta(seconds=60)
                )
            else:
                expected_paise = inr_to_paise(refund.amount)
                if (
                    gw_refund.amount_paise != expected_paise
                    or gw_refund.currency.upper() != refund.currency
                ):
                    raise CommerceError(
                        "REFUND_AMOUNT_MISMATCH",
                        "Gateway refund amount or currency did not match the captured payment.",
                        status_code=502,
                    )
                if gw_refund.payment_id and gw_refund.payment_id != payment.gateway_payment_id:
                    raise CommerceError(
                        "REFUND_PAYMENT_MISMATCH",
                        "Gateway refund payment ID did not match the captured payment.",
                        status_code=502,
                    )
                prev_status = refund.status
                refund.gateway_refund_id = gw_refund.id
                refund.failure_reason = None
                if gw_refund.status == "failed":
                    if _can_transition_refund(refund.status, "FAILED"):
                        refund.status = "FAILED"
                        refund.failure_reason = "Payment gateway reported the refund failed."
                        _record_refund_audit(
                            session,
                            refund_id=refund.id,
                            from_status=prev_status,
                            to_status="FAILED",
                            actor=worker_id,
                            reason=refund.failure_reason,
                            error_code="GATEWAY_REFUND_FAILED",
                        )
                    backoff = min(3600, 30 * (2 ** min(6, max(0, refund.attempt_count - 1))))
                    refund.next_retry_at = done_now + timedelta(seconds=backoff)
                else:
                    # Never mark COMPLETED just because POST /refund accepted the request;
                    # require verified refund.processed webhook or authoritative GET reconciliation.
                    if _can_transition_refund(refund.status, "PROCESSING"):
                        refund.status = "PROCESSING"
                        _record_refund_audit(
                            session,
                            refund_id=refund.id,
                            from_status=prev_status,
                            to_status="PROCESSING",
                            actor=worker_id,
                            reason="Refund submitted to gateway; awaiting processed confirmation",
                        )
                    refund.next_retry_at = done_now + timedelta(seconds=60)
            refund.updated_at = done_now
            session.commit()
            session.refresh(refund)
            return refund
        except CommerceError as exc:
            dispatch_error = (exc.code, exc.message[:300])

    # Failure path: preserve recoverable FAILED state (never regress PROCESSING to FAILED on lookup blip).
    err_code, err_msg = dispatch_error or ("UNKNOWN_ERROR", "Refund dispatch failed.")
    prev_status = refund.status
    if refund.status != "PROCESSING" or err_code != "REFUND_RECONCILE_PENDING":
        if _can_transition_refund(refund.status, "FAILED"):
            refund.status = "FAILED"
    refund.failure_reason = err_msg
    backoff_seconds = min(3600, 30 * (2 ** min(6, max(0, refund.attempt_count - 1))))
    refund.next_retry_at = done_now + timedelta(seconds=backoff_seconds)
    refund.updated_at = done_now
    _record_refund_audit(
        session,
        refund_id=refund.id,
        from_status=prev_status,
        to_status=refund.status,
        actor=worker_id,
        reason=err_msg,
        error_code=err_code,
    )
    session.commit()
    session.refresh(refund)
    return refund


def recover_pending_refunds(
    session: Session,
    settings: Settings,
    *,
    max_items: int = 50,
    worker_id: str = "refund_recovery_cli",
    max_attempts: int = DEFAULT_REFUND_MAX_ATTEMPTS,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> dict[str, int]:
    """Bounded recovery sweep for due PENDING/FAILED refunds and stale PROCESSING obligations."""
    now = utc_now()
    bounded = max(1, min(200, int(max_items)))
    due_ids = list(
        session.scalars(
            select(Refund.id)
            .where(
                Refund.status.in_(("PENDING", "FAILED", "PROCESSING")),
                or_(Refund.locked_until.is_(None), Refund.locked_until <= now),
                or_(Refund.next_retry_at.is_(None), Refund.next_retry_at <= now),
                Refund.attempt_count < max_attempts,
            )
            .order_by(Refund.created_at.asc(), Refund.id.asc())
            .limit(bounded)
        ).all()
    )
    stats = {"scanned": len(due_ids), "completed": 0, "processing": 0, "failed": 0, "skipped": 0}
    for rid in due_ids:
        updated = dispatch_pending_refund(
            session,
            rid,
            settings,
            razorpay_client=razorpay_client,
            worker_id=worker_id,
            max_attempts=max_attempts,
        )
        if updated is None:
            stats["skipped"] += 1
        elif updated.status == "COMPLETED":
            stats["completed"] += 1
        elif updated.status == "PROCESSING":
            stats["processing"] += 1
        else:
            stats["failed"] += 1
    return stats


def initiate_or_retry_refund(
    session: Session,
    *,
    payment_id: uuid.UUID,
    actor: User,
    settings: Settings,
    reason: str | None = None,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> RefundView:
    """Authorized idempotent refund initiation or retry.

    SECURITY: Delivery operators do NOT have global financial retry authority.
    Only the owning customer or the owning restaurant operator is authorized.
    """
    payment = session.get(Payment, payment_id)
    if payment is None:
        raise CommerceError("NOT_FOUND", "Payment not found", status_code=404)

    order = session.get(Order, payment.order_id)
    if order is None:
        raise CommerceError("NOT_FOUND", "Associated order not found", status_code=404)

    allowed = (
        (actor.role == "restaurant_operator" and actor.restaurant_id == order.restaurant_id)
        or (payment.user_id == actor.id)
    )
    if not allowed:
        raise CommerceError("NOT_FOUND", "Payment not found", status_code=404)

    existing = get_latest_refund_for_payment(session, payment.id)
    if existing is None and order.status not in {"CANCELLED", "REJECTED"}:
        raise CommerceError(
            "INVALID_ORDER_STATE",
            f"Refunds can only be initiated for CANCELLED or REJECTED orders (current: '{order.status}').",
            status_code=409,
        )

    if existing is not None and existing.status in {"PROCESSING", "COMPLETED"}:
        return _build_refund_view(existing)

    if payment.status == "REFUNDED":
        if existing is not None:
            return _build_refund_view(existing)
        raise CommerceError(
            "ALREADY_REFUNDED",
            "This payment has already been refunded.",
            status_code=409,
        )

    if payment.status != "CAPTURED" or not payment.signature_verified:
        raise CommerceError(
            "PAYMENT_NOT_CAPTURED",
            "Only verified CAPTURED payments are eligible for a refund.",
            status_code=409,
        )

    if existing is None:
        locked_order = _lock_order(session, order.id)
        assert locked_order is not None
        _lock_order_payments(session, locked_order.id)
        existing, _created = _upsert_refund_obligation(
            session,
            order=locked_order,
            payment=payment,
            reason=reason,
            initiated_by="manual_retry",
            actor=f"user:{actor.id}",
        )
        session.commit()
    elif reason and reason.strip() and not existing.reason:
        existing.reason = reason.strip()[:300]
        existing.updated_at = utc_now()
        session.commit()

    updated = dispatch_pending_refund(
        session,
        existing.id,
        settings,
        razorpay_client=razorpay_client,
        worker_id=f"manual:{actor.id}",
        force=True,
    )
    assert updated is not None
    return _build_refund_view(updated)


def _extract_webhook_entities(
    payload: dict[str, Any],
) -> tuple[str | None, str | None, int | None, str | None, str | None, str | None, dict[str, str]]:
    """Extract (gw_order_id, gw_payment_id, amount_paise, currency, error_desc, gw_refund_id, refund_notes)."""
    inner = payload.get("payload") or {}
    payment_entity = (inner.get("payment") or {}).get("entity") or {}
    order_entity = (inner.get("order") or {}).get("entity") or {}
    refund_entity = (inner.get("refund") or {}).get("entity") or {}

    event_type = str(payload.get("event") or "").strip()
    is_refund_event = event_type.startswith("refund.")

    gw_order_id = payment_entity.get("order_id") or order_entity.get("id")
    gw_payment_id = (
        refund_entity.get("payment_id") if is_refund_event else payment_entity.get("id")
    ) or payment_entity.get("id") or refund_entity.get("payment_id")
    gw_refund_id = refund_entity.get("id") if is_refund_event else None

    if is_refund_event:
        amount_raw = refund_entity.get("amount")
        currency_raw = refund_entity.get("currency")
    else:
        amount_raw = payment_entity.get("amount") or order_entity.get("amount")
        currency_raw = payment_entity.get("currency") or order_entity.get("currency")

    amount_paise = int(amount_raw) if amount_raw is not None else None
    currency = str(currency_raw).upper() if currency_raw else None
    err_desc = (
        refund_entity.get("error_description")
        if is_refund_event
        else payment_entity.get("error_description")
    )
    raw_notes = refund_entity.get("notes") if isinstance(refund_entity.get("notes"), dict) else {}
    refund_notes = {str(k): str(v) for k, v in raw_notes.items()}
    return (
        str(gw_order_id) if gw_order_id else None,
        str(gw_payment_id) if gw_payment_id else None,
        amount_paise,
        currency,
        str(err_desc)[:240] if err_desc else None,
        str(gw_refund_id).strip() if gw_refund_id and str(gw_refund_id).strip() else None,
        refund_notes,
    )


def process_webhook(
    session: Session,
    settings: Settings,
    *,
    raw_body: bytes,
    signature_header: str | None,
    event_id_header: str | None,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> WebhookAckResponse:
    """Verify raw webhook HMAC signature and apply payment/refund state changes atomically.

    Enforces canonical Order -> Payment -> Refund lock order and persists durable refund
    obligations if a capture arrives after cancellation/rejection or duplicates an existing capture.
    """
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

    pending_refund_ids: list[uuid.UUID] = []
    try:
        already = session.scalar(
            select(PaymentWebhookEvent.id).where(PaymentWebhookEvent.event_id == event_id)
        )
        if already is not None:
            return WebhookAckResponse(status="duplicate", event_id=event_id, event_type=event_type)

        (
            gw_order_id,
            gw_payment_id,
            amount_paise,
            currency,
            err_desc,
            gw_refund_id,
            refund_notes,
        ) = _extract_webhook_entities(payload)

        # Register webhook event first (unique index protects against concurrent duplicates).
        event_row = PaymentWebhookEvent(
            event_id=event_id,
            event_type=event_type,
            gateway_order_id=gw_order_id,
            gateway_payment_id=gw_payment_id,
        )
        session.add(event_row)
        session.flush()

        # Unlocked lookup to resolve order_id so we always lock Order FIRST.
        target_payment_ref: Payment | None = None
        if gw_order_id:
            target_payment_ref = session.scalar(
                select(Payment).where(Payment.gateway_order_id == gw_order_id)
            )
        if target_payment_ref is None and gw_payment_id:
            target_payment_ref = session.scalar(
                select(Payment).where(Payment.gateway_payment_id == gw_payment_id)
            )

        if target_payment_ref is None:
            session.commit()
            return WebhookAckResponse(status="ignored", event_id=event_id, event_type=event_type)

        order = _lock_order(session, target_payment_ref.order_id)
        all_payments = (
            _lock_order_payments(session, order.id) if order is not None else []
        )
        payment = next((p for p in all_payments if p.id == target_payment_ref.id), None)
        if order is None or payment is None:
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
            # Atomic invariant: check late capture after CANCELLED/REJECTED OR duplicate capture!
            if payment.status == "CAPTURED" and payment.signature_verified:
                pending_refund_ids = ensure_refund_obligations_for_order(
                    session,
                    order=order,
                    payments=all_payments,
                    reason=(
                        f"Late payment capture webhook after order {order.status}"
                        if order.status in {"CANCELLED", "REJECTED"}
                        else "Duplicate or excess payment capture webhook"
                    ),
                    initiated_by=(
                        "late_capture_after_cancel"
                        if order.status in {"CANCELLED", "REJECTED"}
                        else "overpayment_duplicate_capture"
                    ),
                    actor=f"webhook:{event_type}",
                )
        elif event_type == "payment.authorized":
            if gw_payment_id and payment.gateway_payment_id is None:
                payment.gateway_payment_id = gw_payment_id
            if _can_transition(payment.status, "AUTHORIZED"):
                payment.status = "AUTHORIZED"
                payment.signature_verified = True
                payment.updated_at = now
        elif event_type == "payment.failed":
            if _can_transition(payment.status, "FAILED"):
                if gw_payment_id and payment.gateway_payment_id is None:
                    payment.gateway_payment_id = gw_payment_id
                payment.status = "FAILED"
                payment.failure_reason = err_desc or "Payment failed."
                payment.updated_at = now
        elif event_type in {"refund.created", "refund.processed", "refund.failed"}:
            # Strict validation: refund webhooks MUST carry a gateway refund ID, amount, and currency.
            if not gw_refund_id or amount_paise is None or currency is None:
                logger.warning(
                    "Refund webhook missing required refund entity fields ignored: event_id=%s",
                    event_id,
                )
                session.commit()
                return WebhookAckResponse(
                    status="ignored",
                    event_id=event_id,
                    event_type=event_type,
                    payment_status=payment.status,  # type: ignore[arg-type]
                )
            if payment.status not in {"CAPTURED", "REFUNDED"}:
                logger.warning(
                    "Refund webhook ignored for non-captured payment: event_id=%s payment_id=%s status=%s",
                    event_id,
                    payment.id,
                    payment.status,
                )
                session.commit()
                return WebhookAckResponse(
                    status="ignored",
                    event_id=event_id,
                    event_type=event_type,
                    payment_status=payment.status,  # type: ignore[arg-type]
                )
            if (
                not payment.gateway_payment_id
                or not gw_payment_id
                or payment.gateway_payment_id != gw_payment_id
            ):
                logger.warning(
                    "Refund webhook gateway_payment_id mismatch ignored: event_id=%s payment_id=%s",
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
            expected_paise = inr_to_paise(payment.amount)
            if amount_paise != expected_paise or currency != payment.currency:
                logger.warning(
                    "Refund webhook amount/currency mismatch ignored: event_id=%s payment_id=%s",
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

            # Match strictly by gateway_refund_id; NEVER silently guess from unrelated rows.
            r_stmt = select(Refund).where(Refund.gateway_refund_id == gw_refund_id)
            if _is_postgres(session):
                r_stmt = r_stmt.with_for_update()
            refund_row = session.scalar(r_stmt)
            if refund_row is not None and refund_row.payment_id != payment.id:
                logger.warning(
                    "Refund webhook payment mismatch ignored: event_id=%s refund_id=%s",
                    event_id,
                    gw_refund_id,
                )
                session.commit()
                return WebhookAckResponse(
                    status="ignored",
                    event_id=event_id,
                    event_type=event_type,
                    payment_status=payment.status,  # type: ignore[arg-type]
                )

            if refund_row is None:
                # Attach strictly if a single unattached refund row exists for THIS exact payment
                # (enforced unique by uq_refunds_payment_id) AND any supplied idempotency note matches.
                note_idem = refund_notes.get("idempotency_key")
                p_ref_stmt = select(Refund).where(
                    Refund.payment_id == payment.id,
                    Refund.gateway_refund_id.is_(None),
                )
                if _is_postgres(session):
                    p_ref_stmt = p_ref_stmt.with_for_update()
                unattached = session.scalar(p_ref_stmt)
                if unattached is not None and (
                    note_idem is None or note_idem == unattached.idempotency_key
                ):
                    refund_row = unattached
                    refund_row.gateway_refund_id = gw_refund_id
                else:
                    # Ensure we do not collide with a differently-bound existing refund row.
                    any_for_payment = session.scalar(
                        select(Refund).where(Refund.payment_id == payment.id)
                    )
                    if any_for_payment is not None:
                        logger.warning(
                            "Conflicting gateway_refund_id ignored: event_id=%s payment_id=%s",
                            event_id,
                            payment.id,
                        )
                        session.commit()
                        return WebhookAckResponse(
                            status="ignored",
                            event_id=event_id,
                            event_type=event_type,
                            payment_status=payment.status,  # type: ignore[arg-type]
                            refund_status=any_for_payment.status,  # type: ignore[arg-type]
                        )
                    refund_row = Refund(
                        payment_id=payment.id,
                        order_id=payment.order_id,
                        user_id=payment.user_id,
                        idempotency_key=f"refund_{payment.id}",
                        gateway=payment.gateway,
                        gateway_refund_id=gw_refund_id,
                        amount=money(payment.amount),
                        currency=payment.currency,
                        status="PENDING",
                        initiated_by="gateway_webhook",
                        attempt_count=0,
                    )
                    session.add(refund_row)
                    session.flush()
                    _record_refund_audit(
                        session,
                        refund_id=refund_row.id,
                        from_status=None,
                        to_status="PENDING",
                        actor=f"webhook:{event_type}",
                        reason="Reconciled externally initiated refund webhook",
                    )

            prev_status = refund_row.status
            if event_type == "refund.created":
                if _can_transition_refund(refund_row.status, "PROCESSING"):
                    refund_row.status = "PROCESSING"
                    refund_row.failure_reason = None
                    refund_row.next_retry_at = now + timedelta(seconds=60)
                    refund_row.updated_at = now
                    _record_refund_audit(
                        session,
                        refund_id=refund_row.id,
                        from_status=prev_status,
                        to_status="PROCESSING",
                        actor=f"webhook:{event_type}",
                    )
            elif event_type == "refund.processed":
                if _can_transition_refund(refund_row.status, "COMPLETED"):
                    refund_row.status = "COMPLETED"
                    refund_row.failure_reason = None
                    refund_row.completed_at = now
                    refund_row.next_retry_at = None
                    refund_row.locked_until = None
                    refund_row.locked_by = None
                    refund_row.updated_at = now
                    _record_refund_audit(
                        session,
                        refund_id=refund_row.id,
                        from_status=prev_status,
                        to_status="COMPLETED",
                        actor=f"webhook:{event_type}",
                    )
                if _can_transition(payment.status, "REFUNDED"):
                    payment.status = "REFUNDED"
                    payment.updated_at = now
            elif event_type == "refund.failed":
                if _can_transition_refund(refund_row.status, "FAILED"):
                    refund_row.status = "FAILED"
                    refund_row.failure_reason = err_desc or "Refund failed at the payment gateway."
                    refund_row.next_retry_at = now + timedelta(seconds=30)
                    refund_row.locked_until = None
                    refund_row.locked_by = None
                    refund_row.updated_at = now
                    _record_refund_audit(
                        session,
                        refund_id=refund_row.id,
                        from_status=prev_status,
                        to_status="FAILED",
                        actor=f"webhook:{event_type}",
                        reason=refund_row.failure_reason,
                        error_code="GATEWAY_REFUND_FAILED",
                    )

            session.commit()
            return WebhookAckResponse(
                status="processed",
                event_id=event_id,
                event_type=event_type,
                payment_status=payment.status,  # type: ignore[arg-type]
                refund_status=refund_row.status,  # type: ignore[arg-type]
            )
        else:
            session.commit()
            return WebhookAckResponse(
                status="ignored",
                event_id=event_id,
                event_type=event_type,
                payment_status=payment.status,  # type: ignore[arg-type]
            )

        session.commit()
        resp = WebhookAckResponse(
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

    for rid in pending_refund_ids:
        dispatch_pending_refund(
            session, rid, settings, razorpay_client=razorpay_client, worker_id="webhook_dispatch"
        )
    return resp
