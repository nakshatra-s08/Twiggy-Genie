"""Authenticated order preview, placement, tracking, cancellation, and simulator routes (/api/orders)."""

from __future__ import annotations

import asyncio
import json
import uuid

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.commerce.orders import (
    advance_order_status,
    cancel_order,
    confirm_high_value_order,
    list_orders,
    place_order,
    preview_order,
    reorder_into_fresh_cart,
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
from app.database.connection import get_db, get_session_factory
from app.database.models import User
from app.delivery.events import tracking_bus
from app.delivery.schemas import OrderTrackingSnapshot, ReorderResult
from app.delivery.service import build_order_tracking_snapshot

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
    settings: Settings = Depends(get_settings),
) -> CancelOrderResult:
    reason = payload.reason if payload is not None else None
    return cancel_order(db, current_user.id, order_id, reason=reason, settings=settings)


@router.get(
    "/{order_id}/tracking",
    response_model=OrderTrackingSnapshot,
    summary="Get complete 8-stage order & simulated delivery tracking snapshot",
)
def read_order_tracking(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> OrderTrackingSnapshot:
    return build_order_tracking_snapshot(db, order_id, current_user, settings)


@router.get(
    "/{order_id}/events",
    summary="Authenticated SSE stream of real-time order and simulated delivery updates",
)
async def stream_order_events(
    order_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> StreamingResponse:
    # Authorize strictly before opening SSE stream (prevents cross-user event leakage).
    initial_snapshot = build_order_tracking_snapshot(db, order_id, current_user, settings)
    user_id = current_user.id
    # Streaming can remain open for minutes. Release the request session's checked-out
    # connection now; the generator opens short-lived sessions for each authoritative poll.
    db.close()
    session_factory = get_session_factory()

    def _snapshot_sig(snap: OrderTrackingSnapshot) -> tuple:
        return (
            snap.order_status,
            snap.updated_at.isoformat() if snap.updated_at else "",
            snap.delivery_status,
            snap.simulated_latitude,
            snap.simulated_longitude,
            snap.is_live_gps,
            snap.location_source,
            snap.location_stale,
            snap.payment_status,
            snap.refund_status,
        )

    async def event_generator():
        queue, sub = tracking_bus.subscribe(order_id)
        poll_seconds = settings.sse_db_poll_seconds
        wait_timeout = poll_seconds if poll_seconds > 0 else 15.0
        last_sig = _snapshot_sig(initial_snapshot)
        poll_seq = 0
        try:
            init_payload = initial_snapshot.model_dump(mode="json")
            yield f"id: 0\nevent: snapshot\ndata: {json.dumps(init_payload)}\n\n"
            if initial_snapshot.order_status in {"DELIVERED", "CANCELLED", "REJECTED"}:
                return

            while True:
                if await request.is_disconnected():
                    break
                event: dict | None = None
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=wait_timeout)
                except TimeoutError:
                    if poll_seconds <= 0:
                        yield ": keepalive\n\n"
                        continue
                    # M3 multi-worker fallback: poll authoritative DB state when no local bus event arrived.
                    with session_factory() as fresh_db:
                        fresh_user = fresh_db.get(User, user_id)
                        if fresh_user is None or not fresh_user.is_active:
                            break
                        snap = build_order_tracking_snapshot(fresh_db, order_id, fresh_user, settings)
                    cur_sig = _snapshot_sig(snap)
                    if cur_sig == last_sig:
                        yield ": keepalive\n\n"
                        continue
                    last_sig = cur_sig
                    poll_seq += 1
                    payload = snap.model_dump(mode="json")
                    yield f"id: db-{poll_seq}\nevent: tracking\ndata: {json.dumps(payload)}\n\n"
                    if snap.order_status in {"DELIVERED", "CANCELLED", "REJECTED"}:
                        break
                    continue

                with session_factory() as fresh_db:
                    fresh_user = fresh_db.get(User, user_id)
                    if fresh_user is None or not fresh_user.is_active:
                        break
                    snap = build_order_tracking_snapshot(fresh_db, order_id, fresh_user, settings)
                last_sig = _snapshot_sig(snap)
                payload = snap.model_dump(mode="json")
                evt_id = event.get("event_id", "0")
                yield f"id: {evt_id}\nevent: tracking\ndata: {json.dumps(payload)}\n\n"
                if snap.order_status in {"DELIVERED", "CANCELLED", "REJECTED"}:
                    break
        finally:
            tracking_bus.unsubscribe(order_id, sub)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/{order_id}/reorder",
    response_model=ReorderResult,
    summary="Rebuild a fresh cart from a past order enforcing all dietary, allergen, and availability rules",
)
def reorder_past_order(
    order_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReorderResult:
    return reorder_into_fresh_cart(db, current_user.id, order_id, settings)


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
