"""FastAPI router for Razorpay payment creation, verification, lookup, and webhooks."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User
from app.payments.schemas import (
    CreatePaymentRequest,
    CreatePaymentResponse,
    PaymentView,
    RefundRequest,
    RefundView,
    VerifyPaymentRequest,
    WebhookAckResponse,
)
from app.payments.service import (
    create_payment,
    get_payment,
    initiate_or_retry_refund,
    process_webhook,
    verify_payment,
)

router = APIRouter(prefix="/api/payments", tags=["Payments"])


@router.post(
    "/create",
    response_model=CreatePaymentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or reuse a Razorpay test-mode payment order for an eligible PLACED order",
)
def create_order_payment(
    payload: CreatePaymentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CreatePaymentResponse:
    return create_payment(db, current_user, settings, order_id=payload.order_id)


@router.post(
    "/verify",
    response_model=PaymentView,
    status_code=status.HTTP_200_OK,
    summary="Verify Razorpay Checkout payment signature and capture status idempotently",
)
def verify_order_payment(
    payload: VerifyPaymentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaymentView:
    return verify_payment(
        db,
        current_user.id,
        settings,
        payment_id=payload.payment_id,
        razorpay_order_id=payload.razorpay_order_id,
        razorpay_payment_id=payload.razorpay_payment_id,
        razorpay_signature=payload.razorpay_signature,
    )


@router.post(
    "/webhook",
    response_model=WebhookAckResponse,
    status_code=status.HTTP_200_OK,
    summary="Process Razorpay webhooks using raw-body HMAC-SHA256 signature verification",
)
async def handle_razorpay_webhook(
    request: Request,
    x_razorpay_signature: str | None = Header(default=None, alias="X-Razorpay-Signature"),
    x_razorpay_event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WebhookAckResponse:
    raw_body = await request.body()
    return process_webhook(
        db,
        settings,
        raw_body=raw_body,
        signature_header=x_razorpay_signature,
        event_id_header=x_razorpay_event_id,
    )


@router.get(
    "/{payment_id}",
    response_model=PaymentView,
    summary="Retrieve payment details owned by the authenticated user",
)
def read_payment(
    payment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaymentView:
    return get_payment(db, current_user.id, payment_id)


@router.post(
    "/{payment_id}/refund",
    response_model=RefundView,
    status_code=status.HTTP_200_OK,
    summary="Initiate or retry an idempotent refund for a CANCELLED or REJECTED captured order",
)
def request_payment_refund(
    payment_id: uuid.UUID,
    payload: RefundRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RefundView:
    reason = payload.reason if payload is not None else None
    return initiate_or_retry_refund(
        db,
        payment_id=payment_id,
        actor=current_user,
        settings=settings,
        reason=reason,
    )
