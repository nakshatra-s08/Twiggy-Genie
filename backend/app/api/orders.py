"""Authenticated order preview, placement, tracking, cancellation, and simulator routes (/api/orders)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.commerce.orders import (
    advance_order_status,
    cancel_order,
    confirm_high_value_order,
    list_orders,
    place_order,
    preview_order,
    track_order,
)
from app.commerce.schemas import (
    CancelOrderRequest,
    CancelOrderResult,
    ConfirmHighValueRequest,
    ConfirmHighValueResponse,
    OrderListResult,
    OrderPreviewView,
    OrderView,
    PlaceOrderRequest,
    PreviewOrderRequest,
)
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User

router = APIRouter(prefix="/api/orders", tags=["Orders"])


@router.post(
    "/preview",
    response_model=OrderPreviewView,
    summary="Validate cart, calculate totals/ETA, and issue expiring confirmation(s)",
)
def create_order_preview(
    payload: PreviewOrderRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OrderPreviewView:
    max_budget = payload.max_budget if payload is not None else None
    return preview_order(db, current_user.id, settings, max_budget=max_budget)


@router.post(
    "/confirm-high-value",
    response_model=ConfirmHighValueResponse,
    status_code=status.HTTP_200_OK,
    summary="Explicitly approve a high-value (> ₹2,000) order preview and issue its approval token",
)
def approve_high_value_order(
    payload: ConfirmHighValueRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ConfirmHighValueResponse:
    """Must only be invoked from an explicit user approval interaction showing the exact total."""
    return confirm_high_value_order(
        db,
        current_user.id,
        settings,
        confirmation_id=payload.confirmation_id,
        approved_total=payload.approved_total,
    )


@router.post(
    "",
    response_model=OrderView,
    status_code=status.HTTP_201_CREATED,
    summary="Place an order using a valid confirmation ID (and high-value token if > ₹2,000)",
)
def create_order(
    payload: PlaceOrderRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OrderView:
    return place_order(
        db,
        current_user.id,
        settings,
        confirmation_id=payload.confirmation_id,
        high_value_confirmation_id=payload.high_value_confirmation_id,
    )


@router.get(
    "",
    response_model=OrderListResult,
    summary="List orders belonging to the authenticated user",
)
def read_orders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderListResult:
    return list_orders(db, current_user.id)


@router.get(
    "/{order_id}",
    response_model=OrderView,
    summary="Track an order owned by the authenticated user",
)
def read_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderView:
    return track_order(db, current_user.id, order_id)


@router.post(
    "/{order_id}/cancel",
    response_model=CancelOrderResult,
    summary="Cancel an eligible order owned by the authenticated user",
)
def cancel_user_order(
    order_id: uuid.UUID,
    payload: CancelOrderRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CancelOrderResult:
    reason = payload.reason if payload is not None else None
    return cancel_order(db, current_user.id, order_id, reason=reason)


@router.post(
    "/{order_id}/advance",
    response_model=OrderView,
    summary="Deterministic order lifecycle simulator: advance status one step forward",
)
def simulate_advance_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderView:
    return advance_order_status(db, order_id, user_id=current_user.id)
