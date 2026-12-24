"""Delivery partner assignment engine, state machine, and simulator service (Phase 7)."""

from __future__ import annotations

import math
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.commerce.errors import CommerceError
from app.commerce.eta import haversine_km
from app.commerce.orders import build_order_view
from app.config import Settings
from app.database.models import Order, Restaurant, User, utc_now
from app.delivery.models import Delivery, DeliveryPartner
from app.delivery.schemas import (
    DeliveryDashboardResponse,
    DeliveryPartnerView,
    DeliveryTrackingView,
    DeliveryView,
    RestaurantReadyResponse,
)
from app.delivery.simulator import midpoint_coordinates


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
        is_demo=partner.is_demo,
        updated_at=partner.updated_at,
    )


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
            partner.updated_at = now
        session.commit()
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
    """Move a PICKED_UP delivery into IN_TRANSIT and its order to OUT_FOR_DELIVERY."""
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
            mid_lat, mid_lng = midpoint_coordinates(
                delivery.pickup_latitude,
                delivery.pickup_longitude,
                delivery.destination_latitude,
                delivery.destination_longitude,
            )
            partner.status = "ON_DELIVERY"
            partner.current_latitude = mid_lat
            partner.current_longitude = mid_lng
            partner.updated_at = now
        session.commit()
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
            partner.updated_at = now
        session.commit()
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
    return DeliveryTrackingView(
        delivery_id=delivery.id,
        order_id=order.id,
        order_status=order.status,
        delivery_status=delivery.status,  # type: ignore[arg-type]
        partner_name=partner.name if partner else None,
        partner_phone=partner.phone if partner else None,
        partner_vehicle=partner.vehicle_type if partner else None,  # type: ignore[arg-type]
        simulated_latitude=partner.current_latitude if partner else None,
        simulated_longitude=partner.current_longitude if partner else None,
        pickup_latitude=delivery.pickup_latitude,
        pickup_longitude=delivery.pickup_longitude,
        destination_latitude=delivery.destination_latitude,
        destination_longitude=delivery.destination_longitude,
        estimated_delivery_time=delivery.estimated_delivery_time,
        assigned_at=delivery.assigned_at,
        picked_up_at=delivery.picked_up_at,
        in_transit_at=delivery.in_transit_at,
        delivered_at=delivery.delivered_at,
        is_demo=True,
        note="Simulated demo delivery coordinates (not live GPS).",
    )


def list_delivery_partners(session: Session) -> list[DeliveryPartnerView]:
    rows = list(session.scalars(select(DeliveryPartner).order_by(DeliveryPartner.city, DeliveryPartner.id)).all())
    return [_partner_view(r) for r in rows]


def list_delivery_dashboard(session: Session) -> DeliveryDashboardResponse:
    partners = list_delivery_partners(session)
    deliveries_raw = list(
        session.scalars(
            select(Delivery)
            .options(joinedload(Delivery.partner))
            .order_by(Delivery.created_at.desc())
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
    return DeliveryDashboardResponse(
        partners=partners,
        deliveries=views,
        pending_assignments=[v for v in views if v.status == "PENDING_ASSIGNMENT"],
        active_deliveries=[v for v in views if v.status in {"ASSIGNED", "PICKED_UP", "IN_TRANSIT"}],
        completed_deliveries=[v for v in views if v.status in {"DELIVERED", "CANCELLED"}],
        is_demo=True,
    )
