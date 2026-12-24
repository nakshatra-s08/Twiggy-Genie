"""Authenticated restaurant operator routes (/api/restaurant/orders/*)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth.dependencies import require_restaurant_operator
from app.commerce.orders import (
    accept_restaurant_order,
    get_restaurant_order,
    list_restaurant_orders,
    prepare_restaurant_order,
    reject_restaurant_order,
)
from app.commerce.schemas import OrderListResult, OrderView
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User
from app.delivery.schemas import RejectOrderRequest, RestaurantOrderCategory, RestaurantReadyResponse
from app.delivery.service import mark_order_ready_and_assign

router = APIRouter(prefix="/api/restaurant/orders", tags=["Restaurant Operations"])


@router.get(
    "",
    response_model=OrderListResult,
    summary="List orders belonging strictly to the authenticated operator's restaurant",
)
def read_operator_orders(
    category: RestaurantOrderCategory | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    operator: User = Depends(require_restaurant_operator),
    db: Session = Depends(get_db),
) -> OrderListResult:
    assert operator.restaurant_id is not None
    return list_restaurant_orders(
        db,
        operator.restaurant_id,
        category=category,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{order_id}",
    response_model=OrderView,
    summary="Get a single order belonging to the authenticated operator's restaurant",
)
def read_operator_order(
    order_id: uuid.UUID,
    operator: User = Depends(require_restaurant_operator),
    db: Session = Depends(get_db),
) -> OrderView:
    assert operator.restaurant_id is not None
    return get_restaurant_order(db, operator.restaurant_id, order_id)


@router.post(
    "/{order_id}/accept",
    response_model=OrderView,
    summary="Accept a valid paid order (enforces Phase 6 verified CAPTURED payment gate)",
)
def accept_order(
    order_id: uuid.UUID,
    operator: User = Depends(require_restaurant_operator),
    db: Session = Depends(get_db),
) -> OrderView:
    assert operator.restaurant_id is not None
    return accept_restaurant_order(db, operator.restaurant_id, order_id)


@router.post(
    "/{order_id}/reject",
    response_model=OrderView,
    summary="Reject an eligible PLACED order with a mandatory reason",
)
def reject_order(
    order_id: uuid.UUID,
    payload: RejectOrderRequest,
    operator: User = Depends(require_restaurant_operator),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OrderView:
    assert operator.restaurant_id is not None
    return reject_restaurant_order(
        db,
        operator.restaurant_id,
        order_id,
        reason=payload.reason,
        settings=settings,
    )


@router.post(
    "/{order_id}/prepare",
    response_model=OrderView,
    summary="Move an ACCEPTED order into PREPARING",
)
def prepare_order(
    order_id: uuid.UUID,
    operator: User = Depends(require_restaurant_operator),
    db: Session = Depends(get_db),
) -> OrderView:
    assert operator.restaurant_id is not None
    return prepare_restaurant_order(db, operator.restaurant_id, order_id)


@router.post(
    "/{order_id}/ready",
    response_model=RestaurantReadyResponse,
    summary="Mark a PREPARING order READY_FOR_PICKUP and attempt nearest-partner assignment",
)
def mark_order_ready(
    order_id: uuid.UUID,
    operator: User = Depends(require_restaurant_operator),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> RestaurantReadyResponse:
    assert operator.restaurant_id is not None
    return mark_order_ready_and_assign(db, operator.restaurant_id, order_id, settings)
