"""Authenticated delivery operations and tracking routes (/api/deliveries/*)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user, require_delivery_operator
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User
from app.delivery.schemas import (
    AssignDeliveryRequest,
    DeliveryDashboardResponse,
    DeliveryLocationUpdateRequest,
    DeliveryPartnerView,
    DeliveryTrackingView,
    DeliveryView,
)
from app.delivery.service import (
    advance_delivery_location,
    assign_delivery_partner,
    complete_delivery,
    get_delivery_for_user,
    get_delivery_tracking,
    list_delivery_dashboard,
    list_delivery_partners,
    pickup_delivery,
    start_delivery,
    stop_operator_delivery_location,
    update_operator_delivery_location,
)

router = APIRouter(prefix="/api/deliveries", tags=["Delivery Operations"])


@router.get(
    "",
    response_model=DeliveryDashboardResponse,
    summary="List delivery partners, pending assignments, active, and completed deliveries (demo ops)",
)
def read_delivery_dashboard(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
) -> DeliveryDashboardResponse:
    return list_delivery_dashboard(db, limit=limit, offset=offset)


@router.get(
    "/partners",
    response_model=list[DeliveryPartnerView],
    summary="List simulated demo delivery partners (paginated)",
)
def read_partners(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
) -> list[DeliveryPartnerView]:
    return list_delivery_partners(db, limit=limit, offset=offset)


@router.get(
    "/{delivery_id}",
    response_model=DeliveryView,
    summary="Get delivery details (owning customer, owning restaurant operator, or delivery operator)",
)
def read_delivery(
    delivery_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeliveryView:
    return get_delivery_for_user(db, delivery_id, current_user)


@router.get(
    "/{delivery_id}/tracking",
    response_model=DeliveryTrackingView,
    summary="Get simulated delivery tracking coordinates, partner info, and ETA",
)
def read_delivery_tracking(
    delivery_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeliveryTrackingView:
    return get_delivery_tracking(db, delivery_id, current_user, settings=settings)


@router.post(
    "/{delivery_id}/assign",
    response_model=DeliveryView,
    summary="Manually or automatically assign an available partner to a pending delivery",
)
def assign_delivery(
    delivery_id: uuid.UUID,
    payload: AssignDeliveryRequest | None = None,
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeliveryView:
    partner_id = payload.partner_id if payload is not None else None
    return assign_delivery_partner(db, delivery_id, settings, partner_id=partner_id)


@router.post(
    "/{delivery_id}/pickup",
    response_model=DeliveryView,
    summary="Mark an assigned delivery as picked up",
)
def mark_picked_up(
    delivery_id: uuid.UUID,
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
) -> DeliveryView:
    return pickup_delivery(db, delivery_id)


@router.post(
    "/{delivery_id}/start",
    response_model=DeliveryView,
    summary="Move a picked-up delivery into transit (marks order OUT_FOR_DELIVERY)",
)
def start_transit(
    delivery_id: uuid.UUID,
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
) -> DeliveryView:
    return start_delivery(db, delivery_id)


@router.post(
    "/{delivery_id}/advance-location",
    response_model=DeliveryView,
    summary="Deterministically advance simulated partner coordinates forward (+25%, capped at 90%)",
)
def advance_transit_location(
    delivery_id: uuid.UUID,
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeliveryView:
    return advance_delivery_location(db, delivery_id, settings)


@router.post(
    "/{delivery_id}/location",
    response_model=DeliveryView,
    summary="Update active delivery location from an authenticated delivery operator device (GPS or simulated)",
)
def update_delivery_location(
    delivery_id: uuid.UUID,
    payload: DeliveryLocationUpdateRequest,
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DeliveryView:
    return update_operator_delivery_location(
        db,
        delivery_id,
        settings,
        latitude=payload.latitude,
        longitude=payload.longitude,
        accuracy_meters=payload.accuracy_meters,
        source=payload.source,
    )


@router.post(
    "/{delivery_id}/location/stop",
    response_model=DeliveryView,
    summary="Stop sharing operator-reported location and revert active delivery to simulated mode",
)
def stop_delivery_location(
    delivery_id: uuid.UUID,
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
) -> DeliveryView:
    return stop_operator_delivery_location(db, delivery_id)


@router.post(
    "/{delivery_id}/complete",
    response_model=DeliveryView,
    summary="Complete an in-transit delivery (marks order DELIVERED and restores partner availability)",
)
def complete_order_delivery(
    delivery_id: uuid.UUID,
    _operator: User = Depends(require_delivery_operator),
    db: Session = Depends(get_db),
) -> DeliveryView:
    return complete_delivery(db, delivery_id)
