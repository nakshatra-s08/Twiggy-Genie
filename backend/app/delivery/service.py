"""Delivery partner assignment engine, state machine, and simulator service (Phase 7)."""

from __future__ import annotations

import math
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.commerce.confirmation import ensure_utc
from app.commerce.errors import CommerceError
from app.commerce.eta import haversine_km
from app.commerce.orders import build_order_view
from app.config import Settings
from app.database.models import Order, Restaurant, User, utc_now
from app.delivery.events import tracking_bus
from app.delivery.models import ACTIVE_DELIVERY_STATUSES, Delivery, DeliveryPartner
from app.delivery.schemas import (
    DeliveryDashboardResponse,
    DeliveryPartnerView,
    DeliveryTrackingView,
    DeliveryView,
    OrderTrackingSnapshot,
    RestaurantReadyResponse,
    TrackingTimelineStep,
)
from app.delivery.simulator import (
    build_simulated_route_waypoints,
    compute_dynamic_eta,
    estimate_route_progress,
    interpolate_coordinates,
    next_transit_fraction,
)
from app.payments.service import get_latest_refund_for_order, get_primary_payment_for_order


def _is_postgres(session: Session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


def _partner_view(partner: DeliveryPartner) -> DeliveryPartnerView:
    return DeliveryPartnerView(
        id=partner.id,
        name=partner.name,
        phone=partner.phone,
        vehicle_type=partner.vehicle_type,  # type: ignore[arg-type]
        city=partner.city,
        status=partner.status,  # type: ignore[arg-type]
        current_latitude=partner.current_latitude,
        current_longitude=partner.current_longitude,
        location_source=(
            "operator_reported"
            if partner.location_source == "operator_reported"
            else "simulated"
        ),
        location_accuracy_meters=partner.location_accuracy_meters,
        location_updated_at=partner.location_updated_at,
        is_demo=partner.is_demo,
        updated_at=partner.updated_at,
    )


def _compute_progress_percent(delivery: Delivery) -> int:
    if delivery.status == "DELIVERED":
        return 100
    if delivery.status != "IN_TRANSIT" or delivery.partner is None:
        return 0
    frac = estimate_route_progress(
        delivery.pickup_latitude,
        delivery.pickup_longitude,
        delivery.destination_latitude,
        delivery.destination_longitude,
        delivery.partner.current_latitude,
        delivery.partner.current_longitude,
    )
    return int(round(max(0.0, min(1.0, frac)) * 100))


def _delivery_view(delivery: Delivery, *, order: Order | None = None) -> DeliveryView:
    rest_name = None
    if order is not None and order.restaurant is not None:
        rest_name = order.restaurant.name
    return DeliveryView(
        id=delivery.id,
        order_id=delivery.order_id,
        restaurant_id=order.restaurant_id if order else None,
        restaurant_name=rest_name,
        order_status=order.status if order else None,
        delivery_city=order.delivery_city if order else None,
        delivery_address=order.delivery_address if order else None,
        delivery_partner_id=delivery.delivery_partner_id,
        partner=_partner_view(delivery.partner) if delivery.partner else None,
        status=delivery.status,  # type: ignore[arg-type]
        pickup_latitude=delivery.pickup_latitude,
        pickup_longitude=delivery.pickup_longitude,
        destination_latitude=delivery.destination_latitude,
        destination_longitude=delivery.destination_longitude,
        distance_km=(
            Decimal(str(delivery.distance_km)).quantize(Decimal("0.01"))
            if delivery.distance_km is not None
            else None
        ),
        estimated_delivery_time=delivery.estimated_delivery_time,
        progress_percent=_compute_progress_percent(delivery),
        assigned_at=delivery.assigned_at,
        picked_up_at=delivery.picked_up_at,
        in_transit_at=delivery.in_transit_at,
        delivered_at=delivery.delivered_at,
        is_demo=True,
        created_at=delivery.created_at,
        updated_at=delivery.updated_at,
    )


def _claim_nearest_partner(
    session: Session,
    *,
    city: str,
    pickup_lat: float,
    pickup_lng: float,
    preferred_partner_id: str | None = None,
) -> tuple[DeliveryPartner | None, Decimal | None]:
    """Claim the nearest AVAILABLE partner atomically (FOR UPDATE SKIP LOCKED on PostgreSQL)."""
    if preferred_partner_id is not None:
        pid = preferred_partner_id.strip()
        stmt = select(DeliveryPartner).where(DeliveryPartner.id == pid)
        if _is_postgres(session):
            stmt = stmt.with_for_update(skip_locked=True)
        partner = session.scalar(stmt)
        if partner is None:
            # Distinguish nonexistent partner from locked/unavailable partner.
            exists = session.scalar(select(DeliveryPartner.id).where(DeliveryPartner.id == pid))
            if exists is None:
                raise CommerceError("NOT_FOUND", "Delivery partner not found.", status_code=404)
            raise CommerceError(
                "PARTNER_UNAVAILABLE",
                f"Delivery partner '{pid}' is currently busy or offline.",
                status_code=409,
            )
        if partner.status != "AVAILABLE":
            raise CommerceError(
                "PARTNER_UNAVAILABLE",
                f"Delivery partner '{pid}' is currently '{partner.status}'.",
                status_code=409,
            )
        dist = Decimal(
            str(haversine_km(pickup_lat, pickup_lng, partner.current_latitude, partner.current_longitude))
        ).quantize(Decimal("0.01"))
        partner.status = "ASSIGNED"
        partner.updated_at = utc_now()
        return partner, dist

    # Fetch available partners in the restaurant's city (strict city match — never assign across cities).
    candidates = list(
        session.scalars(
            select(DeliveryPartner).where(
                DeliveryPartner.city == city,
                DeliveryPartner.status == "AVAILABLE",
            )
        ).all()
    )
    if not candidates:
        return None, None

    ranked = sorted(
        candidates,
        key=lambda p: (
            haversine_km(pickup_lat, pickup_lng, p.current_latitude, p.current_longitude),
            p.id,
        ),
    )

    for candidate in ranked:
        lock_stmt = select(DeliveryPartner).where(
            DeliveryPartner.id == candidate.id,
            DeliveryPartner.status == "AVAILABLE",
        )
        if _is_postgres(session):
            lock_stmt = lock_stmt.with_for_update(skip_locked=True)
        claimed = session.scalar(lock_stmt)
        if claimed is not None:
            dist = Decimal(
                str(
                    haversine_km(
                        pickup_lat,
                        pickup_lng,
                        claimed.current_latitude,
                        claimed.current_longitude,
                    )
                )
            ).quantize(Decimal("0.01"))
            claimed.status = "ASSIGNED"
            claimed.updated_at = utc_now()
            return claimed, dist

    return None, None


def _compute_eta_timestamp(
    *,
    distance_to_dest_km: float,
    settings: Settings,
    now,
) -> object:
    travel_min = max(1, math.ceil((distance_to_dest_km / settings.assumed_delivery_speed_kmh) * 60.0))
    return now + timedelta(minutes=travel_min)


def mark_order_ready_and_assign(
    session: Session,
    restaurant_id: str,
    order_id: uuid.UUID,
    settings: Settings,
) -> RestaurantReadyResponse:
    """Transition PREPARING -> READY_FOR_PICKUP and attempt nearest-partner assignment atomically."""
    try:
        stmt = (
            select(Order)
            .options(joinedload(Order.items), joinedload(Order.restaurant))
            .where(Order.id == order_id, Order.restaurant_id == restaurant_id)
        )
        if _is_postgres(session):
            stmt = stmt.with_for_update(of=Order)
        order = session.scalar(stmt)
        if order is None:
            raise CommerceError(
                "NOT_FOUND", "Order not found for this restaurant.", status_code=404
            )

        if order.status not in {"PREPARING", "READY_FOR_PICKUP"}:
            raise CommerceError(
                "INVALID_STATUS_TRANSITION",
                f"Order cannot be marked ready from status '{order.status}'. Expected 'PREPARING'.",
                status_code=409,
                details={"current_status": order.status},
            )

        restaurant: Restaurant | None = order.restaurant
        if restaurant is None:
            raise CommerceError("NOT_FOUND", "Restaurant not found.", status_code=404)

        now = utc_now()
        if order.status == "PREPARING":
            order.status = "READY_FOR_PICKUP"
            order.status_updated_at = now
            order.updated_at = now

        d_stmt = select(Delivery).where(Delivery.order_id == order.id)
        if _is_postgres(session):
            d_stmt = d_stmt.with_for_update()
        delivery = session.scalar(d_stmt)

        if delivery is None:
            delivery = Delivery(
                order_id=order.id,
                delivery_partner_id=None,
                status="PENDING_ASSIGNMENT",
                pickup_latitude=restaurant.latitude,
                pickup_longitude=restaurant.longitude,
                destination_latitude=order.delivery_latitude,
                destination_longitude=order.delivery_longitude,
            )
            session.add(delivery)
            session.flush()

        # Assign nearest available partner if still awaiting assignment.
        if delivery.status == "PENDING_ASSIGNMENT" and delivery.delivery_partner_id is None:
            partner, partner_dist = _claim_nearest_partner(
                session,
                city=restaurant.city,
                pickup_lat=restaurant.latitude,
                pickup_lng=restaurant.longitude,
            )
            if partner is not None:
                delivery.delivery_partner_id = partner.id
                delivery.status = "ASSIGNED"
                delivery.distance_km = partner_dist
                delivery.assigned_at = now
                dest_dist = haversine_km(
                    restaurant.latitude,
                    restaurant.longitude,
                    order.delivery_latitude,
                    order.delivery_longitude,
                )
                delivery.estimated_delivery_time = _compute_eta_timestamp(
                    distance_to_dest_km=dest_dist, settings=settings, now=now
                )  # type: ignore[assignment]
                delivery.updated_at = now

        session.commit()
        tracking_bus.publish(order.id, "order_ready")
    except CommerceError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise CommerceError(
            "ASSIGNMENT_CONFLICT",
            "Concurrent delivery assignment conflict. Please retry.",
            status_code=409,
        ) from exc
    except Exception:
        session.rollback()
        raise

    loaded_order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order_id)
    )
    loaded_delivery = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.order_id == order_id)
    )
    assert loaded_order is not None and loaded_delivery is not None
    pending = loaded_delivery.status == "PENDING_ASSIGNMENT"
    msg = (
        "Order is ready for pickup. No delivery partner is currently available in this city; pending assignment."
        if pending
        else f"Order is ready for pickup and assigned to {loaded_delivery.partner.name}."  # type: ignore[union-attr]
    )
    return RestaurantReadyResponse(
        order=build_order_view(loaded_order, session=session),
        delivery=_delivery_view(loaded_delivery, order=loaded_order),
        assignment_pending=pending,
        message=msg,
    )


def assign_delivery_partner(
    session: Session,
    delivery_id: uuid.UUID,
    settings: Settings,
    *,
    partner_id: str | None = None,
) -> DeliveryView:
    """Manually (or automatically) assign an eligible partner to a PENDING_ASSIGNMENT delivery."""
    try:
        stmt = select(Delivery).where(Delivery.id == delivery_id)
        if _is_postgres(session):
            stmt = stmt.with_for_update()
        delivery = session.scalar(stmt)
        if delivery is None:
            raise CommerceError("NOT_FOUND", "Delivery not found.", status_code=404)

        order = session.scalar(
            select(Order).options(joinedload(Order.restaurant)).where(Order.id == delivery.order_id)
        )
        if order is None:
            raise CommerceError("NOT_FOUND", "Associated order not found.", status_code=404)
        if order.status in {"CANCELLED", "REJECTED"}:
            raise CommerceError(
                "INVALID_ORDER_STATE",
                f"Cannot assign delivery for an order in terminal status '{order.status}'.",
                status_code=409,
            )
        if order.status != "READY_FOR_PICKUP":
            raise CommerceError(
                "INVALID_ORDER_STATE",
                f"Only READY_FOR_PICKUP orders can be assigned for delivery (current: '{order.status}').",
                status_code=409,
            )
        if delivery.status == "ASSIGNED" and delivery.delivery_partner_id is not None:
            if partner_id is None or delivery.delivery_partner_id == partner_id.strip():
                loaded = session.scalar(
                    select(Delivery)
                    .options(joinedload(Delivery.partner))
                    .where(Delivery.id == delivery_id)
                )
                assert loaded is not None
                return _delivery_view(loaded, order=order)
            raise CommerceError(
                "DELIVERY_ALREADY_ASSIGNED",
                "This delivery already has an active partner assigned.",
                status_code=409,
            )
        if delivery.status != "PENDING_ASSIGNMENT":
            raise CommerceError(
                "INVALID_DELIVERY_STATE",
                f"Delivery cannot be assigned from status '{delivery.status}'.",
                status_code=409,
            )

        city = order.restaurant.city if order.restaurant else order.delivery_city
        partner, partner_dist = _claim_nearest_partner(
            session,
            city=city,
            pickup_lat=delivery.pickup_latitude,
            pickup_lng=delivery.pickup_longitude,
            preferred_partner_id=partner_id,
        )
        if partner is None:
            raise CommerceError(
                "NO_PARTNER_AVAILABLE",
                f"No delivery partner is currently available in {city}.",
                status_code=409,
            )

        now = utc_now()
        delivery.delivery_partner_id = partner.id
        delivery.status = "ASSIGNED"
        delivery.distance_km = partner_dist
        delivery.assigned_at = now
        dest_dist = haversine_km(
            delivery.pickup_latitude,
            delivery.pickup_longitude,
            delivery.destination_latitude,
            delivery.destination_longitude,
        )
        delivery.estimated_delivery_time = _compute_eta_timestamp(
            distance_to_dest_km=dest_dist, settings=settings, now=now
        )  # type: ignore[assignment]
        delivery.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, "partner_assigned")
    except CommerceError:
        session.rollback()
        raise
    except IntegrityError as exc:
        session.rollback()
        raise CommerceError(
            "ASSIGNMENT_CONFLICT",
            "Partner is already assigned to another active delivery.",
            status_code=409,
        ) from exc
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    order = session.scalar(
        select(Order).options(joinedload(Order.restaurant)).where(Order.id == loaded.order_id)  # type: ignore[union-attr]
    )
    assert loaded is not None
    return _delivery_view(loaded, order=order)


def _load_delivery_for_transition(
    session: Session, delivery_id: uuid.UUID
) -> tuple[Delivery, Order]:
    stmt = select(Delivery).where(Delivery.id == delivery_id)
    if _is_postgres(session):
        stmt = stmt.with_for_update()
    delivery = session.scalar(stmt)
    if delivery is None:
        raise CommerceError("NOT_FOUND", "Delivery not found.", status_code=404)

    order_stmt = select(Order).options(joinedload(Order.restaurant)).where(Order.id == delivery.order_id)
    if _is_postgres(session):
        order_stmt = order_stmt.with_for_update(of=Order)
    order = session.scalar(order_stmt)
    if order is None:
        raise CommerceError("NOT_FOUND", "Associated order not found.", status_code=404)

    if order.status in {"CANCELLED", "REJECTED"}:
        raise CommerceError(
            "INVALID_ORDER_STATE",
            f"Delivery cannot proceed for a '{order.status}' order.",
            status_code=409,
        )
    return delivery, order


def pickup_delivery(session: Session, delivery_id: uuid.UUID) -> DeliveryView:
    """Mark an ASSIGNED delivery as PICKED_UP (idempotent if already PICKED_UP)."""
    try:
        delivery, order = _load_delivery_for_transition(session, delivery_id)
        if delivery.status == "PICKED_UP":
            loaded = session.scalar(
                select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
            )
            assert loaded is not None
            return _delivery_view(loaded, order=order)

        if delivery.status != "ASSIGNED" or not delivery.delivery_partner_id:
            raise CommerceError(
                "INVALID_DELIVERY_STATE",
                f"Delivery must be ASSIGNED before pickup (current: '{delivery.status}').",
                status_code=409,
            )

        now = utc_now()
        delivery.status = "PICKED_UP"
        delivery.picked_up_at = now
        delivery.updated_at = now
        partner = session.get(DeliveryPartner, delivery.delivery_partner_id)
        if partner is not None:
            partner.current_latitude = delivery.pickup_latitude
            partner.current_longitude = delivery.pickup_longitude
            partner.location_source = "simulated"
            partner.location_accuracy_meters = None
            partner.location_updated_at = now
            partner.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, "delivery_picked_up")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    assert loaded is not None
    return _delivery_view(loaded, order=order)


def start_delivery(session: Session, delivery_id: uuid.UUID) -> DeliveryView:
    """Move a PICKED_UP delivery into IN_TRANSIT at deterministic 25% route progress."""
    try:
        delivery, order = _load_delivery_for_transition(session, delivery_id)
        if delivery.status == "IN_TRANSIT":
            loaded = session.scalar(
                select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
            )
            assert loaded is not None
            return _delivery_view(loaded, order=order)

        if delivery.status != "PICKED_UP" or not delivery.delivery_partner_id:
            raise CommerceError(
                "INVALID_DELIVERY_STATE",
                f"Delivery must be PICKED_UP before starting transit (current: '{delivery.status}').",
                status_code=409,
            )

        now = utc_now()
        delivery.status = "IN_TRANSIT"
        delivery.in_transit_at = now
        delivery.updated_at = now

        order.status = "OUT_FOR_DELIVERY"
        order.status_updated_at = now
        order.updated_at = now

        partner = session.get(DeliveryPartner, delivery.delivery_partner_id)
        if partner is not None:
            start_lat, start_lng = interpolate_coordinates(
                delivery.pickup_latitude,
                delivery.pickup_longitude,
                delivery.destination_latitude,
                delivery.destination_longitude,
                0.25,
            )
            partner.status = "ON_DELIVERY"
            partner.current_latitude = start_lat
            partner.current_longitude = start_lng
            partner.location_source = "simulated"
            partner.location_accuracy_meters = None
            partner.location_updated_at = now
            partner.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, "delivery_in_transit")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    assert loaded is not None
    return _delivery_view(loaded, order=order)


def advance_delivery_location(
    session: Session, delivery_id: uuid.UUID, settings: Settings
) -> DeliveryView:
    """Deterministically advance an IN_TRANSIT partner forward (+25%, capped at 90% until complete)."""
    try:
        delivery, order = _load_delivery_for_transition(session, delivery_id)
        if delivery.status != "IN_TRANSIT" or not delivery.delivery_partner_id:
            raise CommerceError(
                "INVALID_DELIVERY_STATE",
                f"Simulated movement is only available while IN_TRANSIT (current: '{delivery.status}').",
                status_code=409,
            )
        partner = session.get(DeliveryPartner, delivery.delivery_partner_id)
        if partner is None:
            raise CommerceError("NOT_FOUND", "Assigned delivery partner not found.", status_code=404)

        cur_progress = estimate_route_progress(
            delivery.pickup_latitude,
            delivery.pickup_longitude,
            delivery.destination_latitude,
            delivery.destination_longitude,
            partner.current_latitude,
            partner.current_longitude,
        )
        next_frac = next_transit_fraction(cur_progress)
        new_lat, new_lng = interpolate_coordinates(
            delivery.pickup_latitude,
            delivery.pickup_longitude,
            delivery.destination_latitude,
            delivery.destination_longitude,
            next_frac,
        )
        now = utc_now()
        partner.current_latitude = new_lat
        partner.current_longitude = new_lng
        partner.location_source = "simulated"
        partner.location_accuracy_meters = None
        partner.location_updated_at = now
        partner.updated_at = now
        rem_km = haversine_km(
            new_lat, new_lng, delivery.destination_latitude, delivery.destination_longitude
        )
        delivery.estimated_delivery_time = _compute_eta_timestamp(
            distance_to_dest_km=rem_km, settings=settings, now=now
        )  # type: ignore[assignment]
        delivery.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, "location_update")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    assert loaded is not None
    return _delivery_view(loaded, order=order)


def update_operator_delivery_location(
    session: Session,
    delivery_id: uuid.UUID,
    settings: Settings,
    *,
    latitude: float,
    longitude: float,
    accuracy_meters: float | None = None,
    source: str = "gps",
) -> DeliveryView:
    """Persist an authenticated delivery operator location update (real GPS or simulator)."""
    try:
        delivery, order = _load_delivery_for_transition(session, delivery_id)
        if delivery.status not in {"ASSIGNED", "PICKED_UP", "IN_TRANSIT"} or not delivery.delivery_partner_id:
            raise CommerceError(
                "INVALID_DELIVERY_STATE",
                f"Location updates require an active delivery (current: '{delivery.status}').",
                status_code=409,
            )
        partner = session.get(DeliveryPartner, delivery.delivery_partner_id)
        if partner is None:
            raise CommerceError("NOT_FOUND", "Assigned delivery partner not found.", status_code=404)

        now = utc_now()
        # SECURITY: Never trust a client claim of hardware-verified GPS.
        # Non-simulated submissions are always recorded as server-controlled "operator_reported".
        norm_source = "simulated" if source == "simulated" else "operator_reported"
        partner.current_latitude = round(float(latitude), 6)
        partner.current_longitude = round(float(longitude), 6)
        partner.location_source = norm_source
        partner.location_accuracy_meters = (
            float(accuracy_meters)
            if (norm_source == "operator_reported" and accuracy_meters is not None)
            else None
        )
        partner.location_updated_at = now
        partner.updated_at = now
        rem_km = haversine_km(
            partner.current_latitude,
            partner.current_longitude,
            delivery.destination_latitude,
            delivery.destination_longitude,
        )
        delivery.estimated_delivery_time = _compute_eta_timestamp(
            distance_to_dest_km=rem_km, settings=settings, now=now
        )  # type: ignore[assignment]
        delivery.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, "location_update")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    assert loaded is not None
    return _delivery_view(loaded, order=order)


def stop_operator_delivery_location(
    session: Session,
    delivery_id: uuid.UUID,
) -> DeliveryView:
    """Clear operator-reported live location sharing for an active delivery."""
    try:
        delivery, order = _load_delivery_for_transition(session, delivery_id)
        if delivery.status not in ACTIVE_DELIVERY_STATUSES or not delivery.delivery_partner_id:
            raise CommerceError(
                "INVALID_DELIVERY_STATE",
                f"Stop-sharing requires an active delivery (current: '{delivery.status}').",
                status_code=409,
            )
        partner = session.get(DeliveryPartner, delivery.delivery_partner_id)
        if partner is None:
            raise CommerceError("NOT_FOUND", "Assigned delivery partner not found.", status_code=404)
        now = utc_now()
        partner.location_source = "simulated"
        partner.location_accuracy_meters = None
        partner.location_updated_at = now
        partner.updated_at = now
        delivery.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, "location_stopped")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    assert loaded is not None
    return _delivery_view(loaded, order=order)


def complete_delivery(session: Session, delivery_id: uuid.UUID) -> DeliveryView:
    """Complete an IN_TRANSIT delivery, mark Order DELIVERED, and restore partner to AVAILABLE."""
    try:
        delivery, order = _load_delivery_for_transition(session, delivery_id)
        if delivery.status == "DELIVERED":
            loaded = session.scalar(
                select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
            )
            assert loaded is not None
            return _delivery_view(loaded, order=order)

        if delivery.status != "IN_TRANSIT" or not delivery.delivery_partner_id:
            raise CommerceError(
                "INVALID_DELIVERY_STATE",
                f"Delivery must be IN_TRANSIT before completion (current: '{delivery.status}').",
                status_code=409,
            )

        now = utc_now()
        delivery.status = "DELIVERED"
        delivery.delivered_at = now
        delivery.updated_at = now

        order.status = "DELIVERED"
        order.status_updated_at = now
        order.updated_at = now

        partner = session.get(DeliveryPartner, delivery.delivery_partner_id)
        if partner is not None:
            partner.status = "AVAILABLE"
            partner.current_latitude = delivery.destination_latitude
            partner.current_longitude = delivery.destination_longitude
            partner.location_source = "simulated"
            partner.location_accuracy_meters = None
            partner.location_updated_at = now
            partner.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, "delivery_completed")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    assert loaded is not None
    return _delivery_view(loaded, order=order)


def _authorize_delivery_access(delivery: Delivery, order: Order, user: User) -> None:
    if user.role == "delivery_operator":
        return
    if user.role == "restaurant_operator" and user.restaurant_id == order.restaurant_id:
        return
    if order.user_id == user.id:
        return
    raise CommerceError("NOT_FOUND", "Delivery not found.", status_code=404)


def get_delivery_for_user(
    session: Session,
    delivery_id: uuid.UUID,
    user: User,
) -> DeliveryView:
    """Return delivery details only if user owns the order, restaurant, or is delivery ops."""
    delivery = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    if delivery is None:
        raise CommerceError("NOT_FOUND", "Delivery not found.", status_code=404)
    order = session.scalar(
        select(Order).options(joinedload(Order.restaurant)).where(Order.id == delivery.order_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Associated order not found.", status_code=404)
    _authorize_delivery_access(delivery, order, user)
    return _delivery_view(delivery, order=order)


def get_delivery_tracking(
    session: Session,
    delivery_id: uuid.UUID,
    user: User,
    settings: Settings | None = None,
) -> DeliveryTrackingView:
    """Return delivery tracking details with simulated coordinates marked explicitly as demo."""
    delivery = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.id == delivery_id)
    )
    if delivery is None:
        raise CommerceError("NOT_FOUND", "Delivery not found.", status_code=404)
    order = session.scalar(
        select(Order).options(joinedload(Order.restaurant)).where(Order.id == delivery.order_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Associated order not found.", status_code=404)
    _authorize_delivery_access(delivery, order, user)

    partner = delivery.partner
    speed = settings.assumed_delivery_speed_kmh if settings is not None else 22.0
    eta_min, eta_max, rem_km, eta_label = compute_dynamic_eta(
        order_status=order.status,
        delivery_status=delivery.status,
        pickup_lat=delivery.pickup_latitude,
        pickup_lng=delivery.pickup_longitude,
        dest_lat=delivery.destination_latitude,
        dest_lng=delivery.destination_longitude,
        partner_lat=partner.current_latitude if partner else None,
        partner_lng=partner.current_longitude if partner else None,
        base_eta_minutes=order.eta_minutes,
        speed_kmh=speed,
    )
    # Do not expose personal phone numbers unnecessarily to customers.
    show_phone = user.role in {"delivery_operator", "restaurant_operator"}
    return DeliveryTrackingView(
        delivery_id=delivery.id,
        order_id=order.id,
        order_status=order.status,
        delivery_status=delivery.status,  # type: ignore[arg-type]
        partner_name=partner.name if partner else None,
        partner_phone=(partner.phone if (partner and show_phone) else None),
        partner_vehicle=partner.vehicle_type if partner else None,  # type: ignore[arg-type]
        simulated_latitude=partner.current_latitude if partner else None,
        simulated_longitude=partner.current_longitude if partner else None,
        pickup_latitude=delivery.pickup_latitude,
        pickup_longitude=delivery.pickup_longitude,
        destination_latitude=delivery.destination_latitude,
        destination_longitude=delivery.destination_longitude,
        progress_percent=_compute_progress_percent(delivery),
        remaining_distance_km=rem_km,
        eta_min_minutes=eta_min,
        eta_max_minutes=eta_max,
        eta_label=eta_label,
        estimated_delivery_time=delivery.estimated_delivery_time,
        assigned_at=delivery.assigned_at,
        picked_up_at=delivery.picked_up_at,
        in_transit_at=delivery.in_transit_at,
        delivered_at=delivery.delivered_at,
        is_demo=True,
        note="Simulated demo delivery coordinates (not live GPS).",
    )


def _build_eight_stage_timeline(
    order: Order, delivery: Delivery | None
) -> tuple[list[TrackingTimelineStep], bool]:
    """Build strictly monotonic 8-stage timeline from authoritative Order + Delivery state.

    Returns (steps, timeline_is_legacy).
    - When a delivery record exists, delivery stages derive ONLY from delivery.status so
      later stages can never appear completed while earlier mandatory stages remain pending.
    - When NO delivery record exists for a historical pre-Phase-7 order already past
      READY_FOR_PICKUP, all mandatory preceding stages are consistently marked completed
      and timeline_is_legacy=True is returned so the UI discloses the legacy record honestly.
    """
    order_status = order.status
    del_status = delivery.status if delivery is not None else None

    if order_status in {"REJECTED", "CANCELLED"}:
        return (
            [
                TrackingTimelineStep(
                    key="PLACED",
                    label="Order placed",
                    state="completed",
                    timestamp=order.created_at,
                ),
                TrackingTimelineStep(
                    key=order_status,  # type: ignore[arg-type]
                    label="Rejected by restaurant" if order_status == "REJECTED" else "Cancelled",
                    state="terminal",
                    timestamp=order.rejected_at if order_status == "REJECTED" else order.cancelled_at,
                ),
            ],
            False,
        )

    is_legacy = delivery is None and order_status in {"OUT_FOR_DELIVERY", "DELIVERED"}

    if delivery is not None:
        partner_assigned = del_status in {"ASSIGNED", "PICKED_UP", "IN_TRANSIT", "DELIVERED"}
        picked_up = del_status in {"PICKED_UP", "IN_TRANSIT", "DELIVERED"}
        in_transit = del_status in {"IN_TRANSIT", "DELIVERED"}
        delivered = del_status == "DELIVERED" and order_status == "DELIVERED"
    elif is_legacy:
        partner_assigned = True
        picked_up = True
        in_transit = order_status in {"OUT_FOR_DELIVERY", "DELIVERED"}
        delivered = order_status == "DELIVERED"
    else:
        partner_assigned = False
        picked_up = False
        in_transit = False
        delivered = False

    stages: list[tuple[str, str, bool, object | None]] = [
        ("PLACED", "Order placed", True, order.created_at),
        (
            "ACCEPTED",
            "Restaurant accepted",
            order_status
            in {"ACCEPTED", "PREPARING", "READY_FOR_PICKUP", "OUT_FOR_DELIVERY", "DELIVERED"},
            None,
        ),
        (
            "PREPARING",
            "Preparing",
            order_status in {"PREPARING", "READY_FOR_PICKUP", "OUT_FOR_DELIVERY", "DELIVERED"},
            None,
        ),
        (
            "READY_FOR_PICKUP",
            "Ready for pickup",
            order_status in {"READY_FOR_PICKUP", "OUT_FOR_DELIVERY", "DELIVERED"},
            None,
        ),
        (
            "PARTNER_ASSIGNED",
            "Delivery partner assigned",
            partner_assigned,
            delivery.assigned_at if delivery else None,
        ),
        (
            "PICKED_UP",
            "Picked up",
            picked_up,
            delivery.picked_up_at if delivery else None,
        ),
        (
            "IN_TRANSIT",
            "On the way",
            in_transit,
            delivery.in_transit_at if delivery else None,
        ),
        (
            "DELIVERED",
            "Delivered",
            delivered,
            delivery.delivered_at if delivery else None,
        ),
    ]

    # Hard monotonicity invariant: no mandatory preceding stage can ever stay False
    # when a later stage is True.
    highest_done = -1
    for idx, (_key, _label, done, _ts) in enumerate(stages):
        if done:
            highest_done = idx

    result: list[TrackingTimelineStep] = []
    for idx, (key, label, _done, ts) in enumerate(stages):
        if idx <= highest_done:
            state = "current" if (idx == highest_done and not delivered) else "completed"
        else:
            state = "pending"
        result.append(
            TrackingTimelineStep(
                key=key,  # type: ignore[arg-type]
                label=label,
                state=state,  # type: ignore[arg-type]
                timestamp=ts,  # type: ignore[arg-type]
            )
        )
    return result, is_legacy


def build_order_tracking_snapshot(
    session: Session,
    order_id: uuid.UUID,
    user: User,
    settings: Settings,
) -> OrderTrackingSnapshot:
    """Return complete authorized Order + Delivery tracking snapshot for any order state."""
    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Order not found.", status_code=404)

    allowed = (
        user.role == "delivery_operator"
        or (user.role == "restaurant_operator" and user.restaurant_id == order.restaurant_id)
        or order.user_id == user.id
    )
    if not allowed:
        raise CommerceError("NOT_FOUND", "Order not found.", status_code=404)

    delivery = session.scalar(
        select(Delivery).options(joinedload(Delivery.partner)).where(Delivery.order_id == order.id)
    )
    partner = delivery.partner if delivery is not None else None
    payment = get_primary_payment_for_order(session, order.id)
    refund = get_latest_refund_for_order(session, order.id)

    pickup_lat = (
        delivery.pickup_latitude
        if delivery is not None
        else (order.restaurant.latitude if order.restaurant else order.delivery_latitude)
    )
    pickup_lng = (
        delivery.pickup_longitude
        if delivery is not None
        else (order.restaurant.longitude if order.restaurant else order.delivery_longitude)
    )
    sim_lat: float | None = None
    sim_lng: float | None = None
    progress_pct = 0
    if delivery is not None and partner is not None:
        sim_lat = partner.current_latitude
        sim_lng = partner.current_longitude
        progress_pct = _compute_progress_percent(delivery)

    eta_min, eta_max, rem_km, eta_label = compute_dynamic_eta(
        order_status=order.status,
        delivery_status=delivery.status if delivery else None,
        pickup_lat=pickup_lat,
        pickup_lng=pickup_lng,
        dest_lat=order.delivery_latitude,
        dest_lng=order.delivery_longitude,
        partner_lat=sim_lat,
        partner_lng=sim_lng,
        base_eta_minutes=order.eta_minutes,
        speed_kmh=settings.assumed_delivery_speed_kmh,
    )

    from app.commerce.confirmation import money
    from app.commerce.schemas import OrderItemView

    latest_ts = order.updated_at
    if delivery is not None and delivery.updated_at and delivery.updated_at > latest_ts:
        latest_ts = delivery.updated_at

    timeline_steps, is_legacy = _build_eight_stage_timeline(order, delivery)
    route_waypoints = build_simulated_route_waypoints(
        pickup_lat,
        pickup_lng,
        order.delivery_latitude,
        order.delivery_longitude,
        steps=10,
    )
    now_utc = utc_now()
    raw_source = (
        "operator_reported"
        if (partner is not None and partner.location_source == "operator_reported")
        else "simulated"
    )
    loc_updated_at = partner.location_updated_at if partner is not None else None
    is_active_del = delivery is not None and delivery.status in ACTIVE_DELIVERY_STATUSES
    is_stale = False
    is_fresh_operator_reported = False
    if raw_source == "operator_reported" and is_active_del:
        if loc_updated_at is None:
            is_stale = True
        else:
            age_seconds = (now_utc - ensure_utc(loc_updated_at)).total_seconds()
            if age_seconds <= settings.gps_freshness_seconds:
                is_fresh_operator_reported = True
            else:
                is_stale = True

    accuracy_m = (
        partner.location_accuracy_meters
        if (partner is not None and is_fresh_operator_reported)
        else None
    )
    if is_fresh_operator_reported:
        mode_label = "OPERATOR-REPORTED LOCATION (UNATTESTED)"
        disclosure = (
            "Browser-reported operator location (unattested — not hardware-verified GPS)."
        )
    elif is_stale:
        mode_label = "SIMULATED / STALE LOCATION"
        disclosure = (
            "Last operator-reported location is stale — not live or hardware-verified GPS."
        )
    else:
        mode_label = "SIMULATED DEMO TRACKING"
        disclosure = (
            "Simulated demo tracking & curved route — not live GPS or real road routing."
        )

    # Only include the delivery address for the owning customer / authorized operator.
    return OrderTrackingSnapshot(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name if order.restaurant else order.restaurant_id,
        order_status=order.status,
        payment_status=payment.status if payment else None,
        is_paid=bool(
            payment is not None and payment.status == "CAPTURED" and payment.signature_verified
        ),
        refund_id=refund.id if refund else None,
        refund_status=refund.status if refund else None,  # type: ignore[arg-type]
        refund_amount=money(refund.amount) if refund else None,
        subtotal=money(order.subtotal),
        delivery_fee=money(order.delivery_fee),
        total=money(order.total),
        currency="INR",
        created_at=order.created_at,
        updated_at=latest_ts,
        cancellation_reason=order.cancel_reason,
        rejection_reason=order.rejection_reason,
        items=[
            OrderItemView(
                id=item.id,
                dish_id=item.dish_id,
                dish_name_snapshot=item.dish_name_snapshot,
                unit_price_snapshot=money(item.unit_price_snapshot),
                quantity=item.quantity,
                line_total=money(item.line_total),
                veg_type_snapshot=item.veg_type_snapshot,  # type: ignore[arg-type]
                jain_friendly_snapshot=item.jain_friendly_snapshot,
                allergens_snapshot=list(item.allergens_snapshot or []),
            )
            for item in order.items
        ],
        delivery_id=delivery.id if delivery else None,
        delivery_status=delivery.status if delivery else None,  # type: ignore[arg-type]
        partner_name=partner.name if partner else None,
        partner_vehicle=partner.vehicle_type if partner else None,  # type: ignore[arg-type]
        pickup_latitude=pickup_lat,
        pickup_longitude=pickup_lng,
        destination_latitude=order.delivery_latitude,
        destination_longitude=order.delivery_longitude,
        destination_address=order.delivery_address,
        destination_is_approximate=bool(order.eta_is_approximate),
        simulated_latitude=sim_lat,
        simulated_longitude=sim_lng,
        route_waypoints=route_waypoints,
        progress_percent=progress_pct,
        remaining_distance_km=rem_km,
        eta_min_minutes=eta_min,
        eta_max_minutes=eta_max,
        eta_label=eta_label,
        estimated_delivery_time=delivery.estimated_delivery_time if delivery else None,
        timeline=timeline_steps,
        timeline_is_legacy=is_legacy,
        is_demo=not is_fresh_operator_reported,
        is_live_gps=is_fresh_operator_reported,
        location_source=raw_source,  # type: ignore[arg-type]
        location_stale=is_stale,
        location_accuracy_meters=accuracy_m,
        location_updated_at=loc_updated_at,
        tracking_mode_label=mode_label,
        simulation_disclosure=disclosure,
    )


def list_delivery_partners(
    session: Session,
    *,
    limit: int = 50,
    offset: int = 0,
) -> list[DeliveryPartnerView]:
    bounded_limit = max(1, min(100, int(limit)))
    bounded_offset = max(0, int(offset))
    rows = list(
        session.scalars(
            select(DeliveryPartner)
            .order_by(DeliveryPartner.city.asc(), DeliveryPartner.id.asc())
            .limit(bounded_limit)
            .offset(bounded_offset)
        ).all()
    )
    return [_partner_view(r) for r in rows]


def list_delivery_dashboard(
    session: Session,
    *,
    limit: int = 50,
    offset: int = 0,
) -> DeliveryDashboardResponse:
    bounded_limit = max(1, min(100, int(limit)))
    bounded_offset = max(0, int(offset))

    total_partners = int(session.scalar(select(func.count(DeliveryPartner.id))) or 0)
    total_deliveries = int(session.scalar(select(func.count(Delivery.id))) or 0)

    partners = list_delivery_partners(session, limit=bounded_limit, offset=bounded_offset)
    deliveries_raw = list(
        session.scalars(
            select(Delivery)
            .options(joinedload(Delivery.partner))
            .order_by(Delivery.created_at.desc(), Delivery.id.desc())
            .limit(bounded_limit)
            .offset(bounded_offset)
        ).all()
    )
    order_ids = [d.order_id for d in deliveries_raw]
    orders_map: dict[uuid.UUID, Order] = {}
    if order_ids:
        orders = list(
            session.scalars(
                select(Order)
                .options(joinedload(Order.restaurant))
                .where(Order.id.in_(order_ids))
            ).unique().all()
        )
        orders_map = {o.id: o for o in orders}

    views = [_delivery_view(d, order=orders_map.get(d.order_id)) for d in deliveries_raw]
    has_more = (bounded_offset + len(views) < total_deliveries) or (
        bounded_offset + len(partners) < total_partners
    )
    return DeliveryDashboardResponse(
        partners=partners,
        deliveries=views,
        pending_assignments=[v for v in views if v.status == "PENDING_ASSIGNMENT"],
        active_deliveries=[v for v in views if v.status in {"ASSIGNED", "PICKED_UP", "IN_TRANSIT"}],
        completed_deliveries=[v for v in views if v.status in {"DELIVERED", "CANCELLED"}],
        total_partners=total_partners,
        total_deliveries=total_deliveries,
        limit=bounded_limit,
        offset=bounded_offset,
        has_more=has_more,
        is_demo=True,
    )
