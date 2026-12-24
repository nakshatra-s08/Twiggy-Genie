"""Strict Pydantic v2 schemas for Razorpay payment endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

PaymentStatusType = Literal[
    "CREATED",
    "PENDING",
    "AUTHORIZED",
    "CAPTURED",
    "FAILED",
    "REFUNDED",
]

RefundStatusType = Literal[
    "PENDING",
    "PROCESSING",
    "COMPLETED",
    "FAILED",
]


class CreatePaymentRequest(BaseModel):
    """Client requests payment creation by order_id ONLY — amount/currency are server-sourced."""

    model_config = ConfigDict(extra="forbid")

    order_id: uuid.UUID


class PaymentPrefill(BaseModel):
    name: str | None = None
    email: str | None = None


class CreatePaymentResponse(BaseModel):
    """Safe public payload passed to Razorpay Checkout (never includes secret keys)."""

    payment_id: uuid.UUID
    order_id: uuid.UUID
    gateway: str = "razorpay"
    gateway_order_id: str
    key_id: str
    amount: Decimal
    amount_paise: int
    currency: str = "INR"
    status: PaymentStatusType
    prefill: PaymentPrefill | None = None
    reused: bool = False


class VerifyPaymentRequest(BaseModel):
    """Razorpay Checkout callback payload; status/amount cannot be supplied by clients."""

    model_config = ConfigDict(extra="forbid")

    payment_id: uuid.UUID | None = None
    razorpay_order_id: str = Field(..., min_length=1, max_length=100)
    razorpay_payment_id: str = Field(..., min_length=1, max_length=100)
    razorpay_signature: str = Field(..., min_length=1, max_length=256)

    @field_validator("razorpay_order_id", "razorpay_payment_id", "razorpay_signature")
    @classmethod
    def _strip_value(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Value must not be empty")
        return stripped


class PaymentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    gateway: str
    gateway_order_id: str
    gateway_payment_id: str | None = None
    amount: Decimal
    currency: str
    status: PaymentStatusType
    signature_verified: bool
    failure_reason: str | None = None
    order_status: str | None = None
    refund_id: uuid.UUID | None = None
    refund_status: RefundStatusType | None = None
    refund_amount: Decimal | None = None
    refund_failure_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class RefundRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=300)


class RefundView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    order_id: uuid.UUID
    gateway: str
    gateway_refund_id: str | None = None
    amount: Decimal
    currency: str
    status: RefundStatusType
    reason: str | None = None
    failure_reason: str | None = None
    initiated_by: str
    attempt_count: int = 0
    next_retry_at: datetime | None = None
    last_attempt_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class WebhookAckResponse(BaseModel):
    status: Literal["processed", "duplicate", "ignored"]
    event_id: str
    event_type: str
    payment_status: PaymentStatusType | None = None
    refund_status: RefundStatusType | None = None
