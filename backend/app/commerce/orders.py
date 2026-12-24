"""Order preview, atomic confirmation-verified placement, tracking, cancellation, and simulator."""

from __future__ import annotations

import secrets
import uuid
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.commerce.cart import get_active_cart
from app.commerce.catalogue import build_restaurant_summary, format_eta_note
from app.commerce.confirmation import (
    compute_cart_snapshot_hash,
    ensure_utc,
    generate_confirmation_token,
    invalidate_user_confirmations,
    money,
)
from app.commerce.errors import CommerceError
from app.commerce.eta import estimate_delivery
from app.commerce.guardrails import check_dish_eligibility, is_restaurant_open
from app.commerce.schemas import (
    CancelOrderResult,
    CartItemView,
    ConfirmHighValueResponse,
    OrderItemView,
    OrderListResult,
    OrderPreviewView,
    OrderTimelineStep,
    OrderView,
)
from app.config import Settings, get_settings
from app.database.models import (
    Cart,
    CartItem,
    Confirmation,
    Order,
    OrderItem,
    UserProfile,
    utc_now,
)
from app.delivery.events import tracking_bus
from app.delivery.models import Delivery
from app.payments.razorpay_client import RazorpayClientProtocol
from app.payments.service import (
    dispatch_pending_refund,
    ensure_refund_obligations_for_order,
    get_latest_refund_for_order,
    get_primary_payment_for_order,
    has_verified_captured_payment,
)

ORDER_LIFECYCLE_SEQUENCE: tuple[str, ...] = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "READY_FOR_PICKUP",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)

NEXT_STATUS_MAP: dict[str, str] = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "READY_FOR_PICKUP",
    "READY_FOR_PICKUP": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}

CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED"})


def _is_postgres(session: Session) -> bool:
    return session.get_bind().dialect.name == "postgresql"


def _validate_cart_for_checkout(
    cart: Cart | None,
    profile: UserProfile,
    settings: Settings,
):
    """Validate non-empty cart, open restaurant, live prices, diet, allergens, and ETA."""
    if cart is None or not cart.items or cart.restaurant is None:
        raise CommerceError(
            "EMPTY_CART",
            "Your cart is empty. Add eligible dishes before previewing or placing an order.",
            status_code=400,
        )

    restaurant = cart.restaurant
    if not is_restaurant_open(restaurant):
        raise CommerceError(
            "RESTAURANT_CLOSED",
            f"Restaurant '{restaurant.name}' ({restaurant.id}) is closed and cannot accept orders.",
            status_code=409,
        )

    ineligible_items: list[dict[str, object]] = []
    item_views: list[CartItemView] = []
    snapshot_tuples: list[tuple[str, int, Decimal]] = []
    subtotal = money(0)
    max_prep = 0

    for item in cart.items:
        dish = item.dish
        if dish.restaurant_id != restaurant.id:
            raise CommerceError(
                "DIFFERENT_RESTAURANT",
                f"Cart item '{dish.id}' does not belong to restaurant '{restaurant.id}'.",
                status_code=409,
            )

        elig = check_dish_eligibility(
            dish,
            diet=profile.diet,
            prohibited_allergens=profile.allergens,
        )
        if not elig.eligible:
            ineligible_items.append(
                {
                    "dish_id": dish.id,
                    "dish_name": dish.name,
                    "reasons": elig.reasons,
                    "allergens": elig.matched_allergens,
                }
            )
            continue

        unit_price = money(dish.price)
        line_total = money(unit_price * item.quantity)
        subtotal = money(subtotal + line_total)
        max_prep = max(max_prep, dish.prep_minutes)
        snapshot_tuples.append((dish.id, item.quantity, unit_price))

        item_views.append(
            CartItemView(
                item_id=item.id,
                dish_id=dish.id,
                dish_name=dish.name,
                veg_type=dish.veg_type,  # type: ignore[arg-type]
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=list(dish.allergens or []),
                prep_minutes=dish.prep_minutes,
                quantity=item.quantity,
                unit_price=unit_price,
                line_total=line_total,
                eligible=True,
                ineligibility_reasons=[],
            )
        )

    if ineligible_items:
        has_allergen = any(bool(entry["allergens"]) for entry in ineligible_items)
        code = "ALLERGEN_VIOLATION" if has_allergen else "DIET_VIOLATION"
        raise CommerceError(
            code,
            "One or more items in your cart violate your dietary or allergen restrictions.",
            status_code=422,
            details={"ineligible_items": ineligible_items},
        )

    delivery_fee = money(settings.delivery_fee_inr)
    total = money(subtotal + delivery_fee)

    eta_est = estimate_delivery(
        restaurant=restaurant,
        prep_minutes=max_prep,
        settings=settings,
        profile=profile,
        fallback_city=restaurant.city,
    )
    if eta_est is None:
        raise CommerceError(
            "DELIVERY_LOCATION_MISSING",
            "Unable to compute delivery ETA without user coordinates or a recognized city.",
            status_code=422,
        )

    snapshot_hash = compute_cart_snapshot_hash(
        restaurant_id=restaurant.id,
        items=snapshot_tuples,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=total,
        delivery_address=eta_est.delivery_address,
        delivery_city=eta_est.delivery_city,
    )
    return restaurant, item_views, subtotal, delivery_fee, total, eta_est, snapshot_hash


def preview_order(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    max_budget: Decimal | None = None,
) -> OrderPreviewView:
    """Validate active cart, calculate totals/ETA, and issue expiring confirmation(s)."""
    profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    if profile is None:
        raise CommerceError("NOT_FOUND", "User profile not found", status_code=404)

    try:
        cart = get_active_cart(session, user_id, for_update=True)
        (
            restaurant,
            item_views,
            subtotal,
            delivery_fee,
            total,
            eta_est,
            snapshot_hash,
        ) = _validate_cart_for_checkout(cart, profile, settings)
        assert cart is not None

        if max_budget is not None and total > money(max_budget):
            raise CommerceError(
                "BUDGET_EXCEEDED",
                f"Order total ₹{total} exceeds the specified budget limit of ₹{money(max_budget)}.",
                status_code=422,
                details={"total": str(total), "max_budget": str(money(max_budget))},
            )

        # Sync cart item price snapshots to the live catalogue prices used in this preview.
        for item in cart.items:
            item.unit_price = money(item.dish.price)

        invalidate_user_confirmations(session, user_id, cart_id=cart.id)

        threshold = money(settings.high_value_threshold_inr)
        requires_hv = total > threshold
        now = utc_now()
        expires_at = now + timedelta(seconds=settings.confirmation_ttl_seconds)

        confirmation = Confirmation(
            confirmation_id=generate_confirmation_token(),
            user_id=user_id,
            cart_id=cart.id,
            cart_version=cart.version,
            cart_snapshot_hash=snapshot_hash,
            total_snapshot=total,
            requires_high_value_confirm=requires_hv,
            # SECURITY: Never mint or return a high-value approval token during preview.
            # It is only issued after explicit user approval via POST /api/orders/confirm-high-value.
            high_value_confirmation_id=None,
            expires_at=expires_at,
        )
        session.add(confirmation)
        session.commit()
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    warnings: list[str] = []
    if eta_est.is_approximate:
        warnings.append(
            "Delivery ETA is approximate using city-centre fallback coordinates; not guaranteed."
        )
    if profile.default_budget is not None and total > money(profile.default_budget):
        warnings.append(
            f"Order total ₹{total} exceeds your default profile budget of ₹{money(profile.default_budget)}."
        )
    if requires_hv:
        warnings.append(
            f"Order total ₹{total} exceeds ₹{threshold}. Explicit additional user approval "
            "via POST /api/orders/confirm-high-value is required before calling place_order."
        )

    eta_note = format_eta_note(eta_est.is_approximate) or ""
    return OrderPreviewView(
        confirmation_id=confirmation.confirmation_id,
        expires_at=confirmation.expires_at,
        restaurant=build_restaurant_summary(
            restaurant,
            distance_km=eta_est.distance_km,
            min_prep_minutes=max((i.prep_minutes for i in item_views), default=None),
            travel_minutes=eta_est.travel_minutes,
            eta_minutes=eta_est.eta_minutes,
            eta_is_approximate=eta_est.is_approximate,
        ),
        items=item_views,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=total,
        distance_km=eta_est.distance_km,
        eta_minutes=eta_est.eta_minutes,
        eta_is_approximate=eta_est.is_approximate,
        eta_note=eta_note,
        delivery_address=eta_est.delivery_address,
        delivery_city=eta_est.delivery_city,
        requires_high_value_confirmation=requires_hv,
        high_value_threshold=threshold,
        warnings=warnings,
    )


def confirm_high_value_order(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    confirmation_id: str,
    approved_total: Decimal | None = None,
) -> ConfirmHighValueResponse:
    """Issue a high-value approval token ONLY after explicit user approval verification.

    Verifies ownership, expiry, unused/uninvalidated state, unchanged cart version and
    SHA-256 snapshot hash, live pricing, eligibility, and that total still exceeds the
    configured high-value threshold.
    """
    token = confirmation_id.strip()
    if not token:
        raise CommerceError(
            "CONFIRMATION_REQUIRED",
            "A valid confirmation_id from preview_order is required.",
            status_code=400,
        )

    try:
        conf_stmt = select(Confirmation).where(Confirmation.confirmation_id == token)
        if _is_postgres(session):
            conf_stmt = conf_stmt.with_for_update()
        confirmation = session.scalar(conf_stmt)

        if confirmation is None:
            raise CommerceError(
                "CONFIRMATION_INVALID",
                "Confirmation ID was not found or is invalid.",
                status_code=404,
            )
        if confirmation.user_id != user_id:
            raise CommerceError(
                "CONFIRMATION_INVALID",
                "Confirmation ID does not belong to the authenticated user.",
                status_code=403,
            )
        if confirmation.consumed_at is not None:
            raise CommerceError(
                "CONFIRMATION_USED",
                "This confirmation ID has already been consumed.",
                status_code=409,
            )
        if confirmation.invalidated_at is not None:
            raise CommerceError(
                "CONFIRMATION_INVALIDATED",
                "This confirmation ID was invalidated because your cart or profile changed. Please preview again.",
                status_code=409,
            )

        now = utc_now()
        if ensure_utc(confirmation.expires_at) <= now:
            raise CommerceError(
                "CONFIRMATION_EXPIRED",
                "This confirmation ID has expired. Please call preview_order again.",
                status_code=409,
            )
        if not confirmation.requires_high_value_confirm:
            raise CommerceError(
                "HIGH_VALUE_CONFIRMATION_NOT_REQUIRED",
                "This order does not exceed the high-value threshold and does not require additional approval.",
                status_code=400,
            )
        if confirmation.high_value_confirmation_id is not None:
            raise CommerceError(
                "HIGH_VALUE_ALREADY_APPROVED",
                "High-value approval has already been issued for this confirmation. Place the order or preview again.",
                status_code=409,
            )

        cart_stmt = select(Cart).where(Cart.id == confirmation.cart_id)
        if _is_postgres(session):
            cart_stmt = cart_stmt.with_for_update()
        cart = session.scalar(cart_stmt)
        if cart is None or cart.user_id != user_id or cart.status != "ACTIVE":
            raise CommerceError(
                "CART_CHANGED",
                "The cart associated with this confirmation is no longer active.",
                status_code=409,
            )
        session.refresh(cart, attribute_names=["items", "restaurant"])
        for item in cart.items:
            session.refresh(item, attribute_names=["dish"])

        if cart.version != confirmation.cart_version:
            raise CommerceError(
                "CART_CHANGED",
                "Your cart was modified after preview. Please preview again.",
                status_code=409,
            )

        profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
        if profile is None:
            raise CommerceError("NOT_FOUND", "User profile not found", status_code=404)

        (
            _restaurant,
            _item_views,
            _subtotal,
            _delivery_fee,
            total,
            _eta_est,
            snapshot_hash,
        ) = _validate_cart_for_checkout(cart, profile, settings)

        threshold = money(settings.high_value_threshold_inr)
        if money(total) <= threshold:
            raise CommerceError(
                "HIGH_VALUE_CONFIRMATION_NOT_REQUIRED",
                f"Current order total ₹{total} does not exceed ₹{threshold}.",
                status_code=400,
            )

        if (
            money(total) != money(confirmation.total_snapshot)
            or not secrets.compare_digest(snapshot_hash, confirmation.cart_snapshot_hash)
        ):
            raise CommerceError(
                "CART_CHANGED",
                "Order contents, pricing, or delivery details changed after preview. Please preview again.",
                status_code=409,
            )

        if approved_total is not None and money(approved_total) != money(total):
            raise CommerceError(
                "TOTAL_MISMATCH",
                f"Approved total ₹{money(approved_total)} does not match the current order total ₹{money(total)}.",
                status_code=409,
                details={"approved_total": str(money(approved_total)), "current_total": str(money(total))},
            )

        hv_token = generate_confirmation_token()
        confirmation.high_value_confirmation_id = hv_token
        session.commit()
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    return ConfirmHighValueResponse(
        confirmation_id=confirmation.confirmation_id,
        high_value_confirmation_id=hv_token,
        approved_total=money(total),
        expires_at=confirmation.expires_at,
        message=(
            f"Explicit high-value approval granted for ₹{money(total)}. "
            "Pass both confirmation_id and high_value_confirmation_id to place_order before expiry."
        ),
    )


def _build_timeline(status: str) -> list[OrderTimelineStep]:
    if status == "CANCELLED":
        return [
            OrderTimelineStep(status="PLACED", reached=True),
            OrderTimelineStep(status="CANCELLED", reached=True),
        ]
    if status == "REJECTED":
        return [
            OrderTimelineStep(status="PLACED", reached=True),
            OrderTimelineStep(status="REJECTED", reached=True),
        ]
    current_idx = ORDER_LIFECYCLE_SEQUENCE.index(status)
    return [
        OrderTimelineStep(status=step, reached=idx <= current_idx)  # type: ignore[arg-type]
        for idx, step in enumerate(ORDER_LIFECYCLE_SEQUENCE)
    ]


def build_order_view(order: Order, *, session: Session | None = None) -> OrderView:
    eta_note = format_eta_note(order.eta_is_approximate) or ""
    payment_id: uuid.UUID | None = None
    payment_status: str | None = None
    is_paid = False
    refund_id: uuid.UUID | None = None
    refund_status: str | None = None
    refund_amount: Decimal | None = None
    refund_failure_reason: str | None = None
    delivery_id: uuid.UUID | None = None
    delivery_status: str | None = None
    delivery_partner_name: str | None = None
    delivery_partner_vehicle: str | None = None
    if session is not None:
        primary_payment = get_primary_payment_for_order(session, order.id)
        if primary_payment is not None:
            payment_id = primary_payment.id
            payment_status = primary_payment.status
            is_paid = (
                primary_payment.status == "CAPTURED"
                and primary_payment.signature_verified is True
            )
        latest_refund = get_latest_refund_for_order(session, order.id)
        if latest_refund is not None:
            refund_id = latest_refund.id
            refund_status = latest_refund.status
            refund_amount = money(latest_refund.amount)
            refund_failure_reason = latest_refund.failure_reason
        delivery = session.scalar(
            select(Delivery)
            .options(joinedload(Delivery.partner))
            .where(Delivery.order_id == order.id)
        )
        if delivery is not None:
            delivery_id = delivery.id
            delivery_status = delivery.status
            if delivery.partner is not None:
                delivery_partner_name = delivery.partner.name
                delivery_partner_vehicle = delivery.partner.vehicle_type
    return OrderView(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        restaurant_name=order.restaurant.name if order.restaurant else order.restaurant_id,
        status=order.status,  # type: ignore[arg-type]
        subtotal=money(order.subtotal),
        delivery_fee=money(order.delivery_fee),
        total=money(order.total),
        distance_km=Decimal(str(order.distance_km)).quantize(Decimal("0.01")),
        eta_minutes=order.eta_minutes,
        eta_is_approximate=order.eta_is_approximate,
        eta_note=eta_note,
        delivery_address=order.delivery_address,
        delivery_city=order.delivery_city,
        can_cancel=order.status in CANCELLABLE_STATUSES,
        timeline=_build_timeline(order.status),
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
        status_updated_at=order.status_updated_at,
        cancelled_at=order.cancelled_at,
        cancel_reason=order.cancel_reason,
        rejected_at=order.rejected_at,
        rejection_reason=order.rejection_reason,
        created_at=order.created_at,
        payment_id=payment_id,
        payment_status=payment_status,  # type: ignore[arg-type]
        is_paid=is_paid,
        refund_id=refund_id,
        refund_status=refund_status,  # type: ignore[arg-type]
        refund_amount=refund_amount,
        refund_failure_reason=refund_failure_reason,
        delivery_id=delivery_id,
        delivery_status=delivery_status,
        delivery_partner_name=delivery_partner_name,
        delivery_partner_vehicle=delivery_partner_vehicle,
    )


def place_order(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    confirmation_id: str,
    high_value_confirmation_id: str | None = None,
) -> OrderView:
    """Atomically verify confirmation(s), revalidate cart/guardrails, and create an order."""
    token = confirmation_id.strip()
    if not token:
        raise CommerceError(
            "CONFIRMATION_REQUIRED",
            "A valid confirmation_id from preview_order is required to place an order.",
            status_code=400,
        )

    try:
        conf_stmt = select(Confirmation).where(Confirmation.confirmation_id == token)
        if _is_postgres(session):
            conf_stmt = conf_stmt.with_for_update()
        confirmation = session.scalar(conf_stmt)

        if confirmation is None:
            raise CommerceError(
                "CONFIRMATION_INVALID",
                "Confirmation ID was not found or is invalid.",
                status_code=404,
            )
        if confirmation.user_id != user_id:
            raise CommerceError(
                "CONFIRMATION_INVALID",
                "Confirmation ID does not belong to the authenticated user.",
                status_code=403,
            )
        if confirmation.consumed_at is not None:
            raise CommerceError(
                "CONFIRMATION_USED",
                "This confirmation ID has already been used.",
                status_code=409,
            )
        if confirmation.invalidated_at is not None:
            raise CommerceError(
                "CONFIRMATION_INVALIDATED",
                "This confirmation ID was invalidated because your cart or profile changed. Please preview again.",
                status_code=409,
            )

        now = utc_now()
        if ensure_utc(confirmation.expires_at) <= now:
            raise CommerceError(
                "CONFIRMATION_EXPIRED",
                "This confirmation ID has expired. Please call preview_order again.",
                status_code=409,
            )

        cart_stmt = select(Cart).where(Cart.id == confirmation.cart_id)
        if _is_postgres(session):
            cart_stmt = cart_stmt.with_for_update()
        cart = session.scalar(cart_stmt)
        if cart is None or cart.user_id != user_id or cart.status != "ACTIVE":
            raise CommerceError(
                "CART_CHANGED",
                "The cart associated with this confirmation is no longer active.",
                status_code=409,
            )
        session.refresh(cart, attribute_names=["items", "restaurant"])
        for item in cart.items:
            session.refresh(item, attribute_names=["dish"])

        if cart.version != confirmation.cart_version:
            raise CommerceError(
                "CART_CHANGED",
                "Your cart was modified after preview. Please preview again.",
                status_code=409,
            )

        profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
        if profile is None:
            raise CommerceError("NOT_FOUND", "User profile not found", status_code=404)

        (
            restaurant,
            _item_views,
            subtotal,
            delivery_fee,
            total,
            eta_est,
            snapshot_hash,
        ) = _validate_cart_for_checkout(cart, profile, settings)

        if (
            money(total) != money(confirmation.total_snapshot)
            or not secrets.compare_digest(snapshot_hash, confirmation.cart_snapshot_hash)
        ):
            raise CommerceError(
                "CART_CHANGED",
                "Order contents, pricing, or delivery details changed after preview. Please preview again.",
                status_code=409,
            )

        threshold = money(settings.high_value_threshold_inr)
        if confirmation.requires_high_value_confirm or total > threshold:
            expected_hv = confirmation.high_value_confirmation_id
            provided_hv = (high_value_confirmation_id or "").strip()
            if (
                not expected_hv
                or not provided_hv
                or confirmation.high_value_confirmed_at is not None
                or not secrets.compare_digest(provided_hv, expected_hv)
            ):
                raise CommerceError(
                    "HIGH_VALUE_CONFIRMATION_REQUIRED",
                    f"Order total ₹{total} exceeds ₹{threshold}. Provide the matching "
                    "high_value_confirmation_id from preview_order to explicitly confirm.",
                    status_code=409,
                    details={"total": str(total), "threshold": str(threshold)},
                )
            confirmation.high_value_confirmed_at = now

        confirmation.consumed_at = now

        order = Order(
            user_id=user_id,
            restaurant_id=restaurant.id,
            cart_id=cart.id,
            confirmation_pk=confirmation.id,
            status="PLACED",
            subtotal=subtotal,
            delivery_fee=delivery_fee,
            total=total,
            eta_minutes=eta_est.eta_minutes,
            eta_is_approximate=eta_est.is_approximate,
            distance_km=eta_est.distance_km,
            delivery_address=eta_est.delivery_address,
            delivery_city=eta_est.delivery_city,
            delivery_latitude=eta_est.delivery_latitude,
            delivery_longitude=eta_est.delivery_longitude,
            status_updated_at=now,
        )
        session.add(order)
        session.flush()

        for item in cart.items:
            dish = item.dish
            unit_price = money(dish.price)
            session.add(
                OrderItem(
                    order_id=order.id,
                    dish_id=dish.id,
                    dish_name_snapshot=dish.name,
                    unit_price_snapshot=unit_price,
                    quantity=item.quantity,
                    line_total=money(unit_price * item.quantity),
                    veg_type_snapshot=dish.veg_type,
                    jain_friendly_snapshot=dish.jain_friendly,
                    allergens_snapshot=list(dish.allergens or []),
                )
            )

        cart.status = "CHECKED_OUT"
        cart.updated_at = now
        session.commit()
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order.id)
    )
    assert loaded is not None
    return build_order_view(loaded, session=session)


def list_orders(session: Session, user_id: uuid.UUID) -> OrderListResult:
    """List all orders belonging strictly to the authenticated user."""
    orders = list(
        session.scalars(
            select(Order)
            .options(joinedload(Order.items), joinedload(Order.restaurant))
            .where(Order.user_id == user_id)
            .order_by(Order.created_at.desc())
        )
        .unique()
        .all()
    )
    return OrderListResult(
        total=len(orders),
        orders=[build_order_view(order, session=session) for order in orders],
    )


def track_order(session: Session, user_id: uuid.UUID, order_id: uuid.UUID) -> OrderView:
    """Return tracking details for an order strictly owned by the authenticated user."""
    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order_id, Order.user_id == user_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Order not found", status_code=404)
    return build_order_view(order, session=session)


def cancel_order(
    session: Session,
    user_id: uuid.UUID,
    order_id: uuid.UUID,
    *,
    reason: str | None = None,
    settings: Settings | None = None,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> CancelOrderResult:
    """Cancel an order owned by the authenticated user only if status allows cancellation.

    If a signature-verified CAPTURED payment exists, a PENDING refund row is persisted
    atomically with the cancellation and dispatched outside the DB transaction so gateway
    outages never lose the refund obligation or roll back the cancellation.
    """
    pending_refund_ids: list[uuid.UUID] = []
    try:
        stmt = select(Order).where(Order.id == order_id, Order.user_id == user_id)
        if _is_postgres(session):
            stmt = stmt.with_for_update()
        order = session.scalar(stmt)
        if order is None:
            raise CommerceError("NOT_FOUND", "Order not found", status_code=404)

        if order.status not in CANCELLABLE_STATUSES:
            raise CommerceError(
                "CANNOT_CANCEL",
                f"Order cannot be cancelled while in status '{order.status}'. "
                f"Cancellation is only permitted in: {', '.join(sorted(CANCELLABLE_STATUSES))}.",
                status_code=409,
                details={"current_status": order.status},
            )

        now = utc_now()
        order.status = "CANCELLED"
        order.cancelled_at = now
        order.cancel_reason = reason.strip() if (reason and reason.strip()) else None
        order.status_updated_at = now
        order.updated_at = now
        # Ensure any pre-created delivery record is also cancelled.
        delivery = session.scalar(select(Delivery).where(Delivery.order_id == order.id))
        if delivery is not None and delivery.status in {"PENDING_ASSIGNMENT", "ASSIGNED"}:
            delivery.status = "CANCELLED"
            delivery.updated_at = now
        # Canonical lock order: Order (held) -> Payment(s) -> Refund(s) across ALL captured attempts.
        pending_refund_ids = ensure_refund_obligations_for_order(
            session,
            order=order,
            reason=order.cancel_reason,
            initiated_by="customer_cancel",
            actor=f"user:{user_id}",
        )
        session.commit()
        tracking_bus.publish(order.id, "order_cancelled")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    primary_refund_id: uuid.UUID | None = pending_refund_ids[0] if pending_refund_ids else None
    refund_status: str | None = None
    refund_amount: Decimal | None = None
    if pending_refund_ids:
        eff_settings = settings if settings is not None else get_settings()
        for rid in pending_refund_ids:
            dispatched = dispatch_pending_refund(
                session,
                rid,
                eff_settings,
                razorpay_client=razorpay_client,
                worker_id="customer_cancel",
            )
            if dispatched is not None and rid == primary_refund_id:
                refund_status = dispatched.status
                refund_amount = money(dispatched.amount)
        tracking_bus.publish(order.id, "refund_updated")

    return CancelOrderResult(
        order_id=order.id,
        status="CANCELLED",
        cancelled_at=order.cancelled_at,  # type: ignore[arg-type]
        reason=order.cancel_reason,
        refund_id=primary_refund_id,
        refund_status=refund_status,  # type: ignore[arg-type]
        refund_amount=refund_amount,
    )


def transition_order_status(
    session: Session,
    order_id: uuid.UUID,
    target_status: str,
    *,
    user_id: uuid.UUID | None = None,
) -> OrderView:
    """Deterministically advance an order along the allowed lifecycle state machine."""
    normalized_target = target_status.strip().upper()
    try:
        stmt = select(Order).where(Order.id == order_id)
        if user_id is not None:
            stmt = stmt.where(Order.user_id == user_id)
        if _is_postgres(session):
            stmt = stmt.with_for_update()
        order = session.scalar(stmt)
        if order is None:
            raise CommerceError("NOT_FOUND", "Order not found", status_code=404)

        allowed_next = NEXT_STATUS_MAP.get(order.status)
        if allowed_next != normalized_target:
            raise CommerceError(
                "INVALID_STATUS_TRANSITION",
                f"Invalid transition from '{order.status}' to '{normalized_target}'. "
                + (
                    f"Next allowed status is '{allowed_next}'."
                    if allowed_next
                    else "Order is already in a terminal state."
                ),
                status_code=409,
                details={
                    "current_status": order.status,
                    "requested_status": normalized_target,
                    "allowed_next": allowed_next,
                },
            )

        # Phase 6 payment gate: unpaid or unverified orders MUST NOT enter restaurant processing.
        if order.status == "PLACED" and normalized_target == "ACCEPTED":
            if not has_verified_captured_payment(session, order.id):
                raise CommerceError(
                    "PAYMENT_REQUIRED",
                    "A verified captured payment is required before the order can enter restaurant processing.",
                    status_code=409,
                    details={"current_status": order.status, "requested_status": normalized_target},
                )

        # Phase 9 consistency guard: when a delivery record exists, do not allow the order
        # to jump to OUT_FOR_DELIVERY or DELIVERED ahead of the delivery lifecycle.
        if normalized_target in {"OUT_FOR_DELIVERY", "DELIVERED"}:
            linked_delivery = session.scalar(select(Delivery).where(Delivery.order_id == order.id))
            if linked_delivery is not None:
                if normalized_target == "OUT_FOR_DELIVERY" and linked_delivery.status not in {
                    "PICKED_UP",
                    "IN_TRANSIT",
                    "DELIVERED",
                }:
                    raise CommerceError(
                        "INVALID_DELIVERY_STATE",
                        f"Order cannot move to OUT_FOR_DELIVERY while delivery is '{linked_delivery.status}'.",
                        status_code=409,
                    )
                if normalized_target == "DELIVERED" and linked_delivery.status != "DELIVERED":
                    raise CommerceError(
                        "INVALID_DELIVERY_STATE",
                        f"Order cannot be marked DELIVERED before delivery is completed (current: '{linked_delivery.status}').",
                        status_code=409,
                    )

        now = utc_now()
        order.status = normalized_target
        order.status_updated_at = now
        order.updated_at = now
        session.commit()
        tracking_bus.publish(order.id, f"order_{normalized_target.lower()}")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    loaded = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order.id)
    )
    assert loaded is not None
    return build_order_view(loaded, session=session)


def advance_order_status(
    session: Session,
    order_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
) -> OrderView:
    """Advance an order one deterministic step forward in the lifecycle simulator."""
    stmt = select(Order).where(Order.id == order_id)
    if user_id is not None:
        stmt = stmt.where(Order.user_id == user_id)
    order = session.scalar(stmt)
    if order is None:
        raise CommerceError("NOT_FOUND", "Order not found", status_code=404)
    next_status = NEXT_STATUS_MAP.get(order.status)
    if next_status is None:
        raise CommerceError(
            "INVALID_STATUS_TRANSITION",
            f"Order in terminal status '{order.status}' cannot advance further.",
            status_code=409,
        )
    return transition_order_status(session, order_id, next_status, user_id=user_id)


# --- Phase 7: Restaurant Operator Scoped Order Operations ---

_RESTAURANT_CATEGORY_STATUSES: dict[str, tuple[str, ...]] = {
    "new": ("PLACED",),
    "preparing": ("ACCEPTED", "PREPARING"),
    "ready": ("READY_FOR_PICKUP", "OUT_FOR_DELIVERY"),
    "completed": ("DELIVERED",),
    "rejected": ("REJECTED", "CANCELLED"),
}


def list_restaurant_orders(
    session: Session,
    restaurant_id: str,
    *,
    category: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> OrderListResult:
    """List orders strictly scoped to the authenticated operator's restaurant_id (paginated)."""
    bounded_limit = max(1, min(100, int(limit)))
    bounded_offset = max(0, int(offset))

    count_stmt = select(func.count(Order.id)).where(Order.restaurant_id == restaurant_id)
    stmt = (
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.restaurant_id == restaurant_id)
    )
    if category:
        allowed = _RESTAURANT_CATEGORY_STATUSES.get(category.strip().lower())
        if allowed:
            count_stmt = count_stmt.where(Order.status.in_(allowed))
            stmt = stmt.where(Order.status.in_(allowed))

    total_count = int(session.scalar(count_stmt) or 0)
    stmt = (
        stmt.order_by(Order.created_at.desc(), Order.id.desc())
        .limit(bounded_limit)
        .offset(bounded_offset)
    )
    orders = list(session.scalars(stmt).unique().all())
    return OrderListResult(
        total=len(orders),
        total_count=total_count,
        limit=bounded_limit,
        offset=bounded_offset,
        has_more=(bounded_offset + len(orders)) < total_count,
        orders=[build_order_view(order, session=session) for order in orders],
    )


def get_restaurant_order(
    session: Session,
    restaurant_id: str,
    order_id: uuid.UUID,
) -> OrderView:
    """Fetch a single order strictly owned by the operator's restaurant."""
    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order_id, Order.restaurant_id == restaurant_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Order not found for this restaurant.", status_code=404)
    return build_order_view(order, session=session)


def accept_restaurant_order(
    session: Session,
    restaurant_id: str,
    order_id: uuid.UUID,
) -> OrderView:
    """Accept a valid PAID order for the operator's restaurant (idempotent if already ACCEPTED)."""
    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order_id, Order.restaurant_id == restaurant_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Order not found for this restaurant.", status_code=404)
    if order.status == "ACCEPTED":
        return build_order_view(order, session=session)
    # Reuses transition_order_status so Phase 6 PAYMENT_REQUIRED gate cannot be bypassed.
    return transition_order_status(session, order_id, "ACCEPTED")


def reject_restaurant_order(
    session: Session,
    restaurant_id: str,
    order_id: uuid.UUID,
    *,
    reason: str,
    settings: Settings | None = None,
    razorpay_client: RazorpayClientProtocol | None = None,
) -> OrderView:
    """Reject an eligible PLACED order owned by the operator's restaurant.

    Atomically records a PENDING refund if a verified CAPTURED payment exists, then
    dispatches the refund to Razorpay after commit.
    """
    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 2:
        raise CommerceError(
            "VALIDATION_ERROR", "A rejection reason is required.", status_code=422
        )

    pending_refund_ids: list[uuid.UUID] = []
    try:
        stmt = select(Order).where(Order.id == order_id, Order.restaurant_id == restaurant_id)
        if _is_postgres(session):
            stmt = stmt.with_for_update()
        order = session.scalar(stmt)
        if order is None:
            raise CommerceError(
                "NOT_FOUND", "Order not found for this restaurant.", status_code=404
            )
        if order.status == "REJECTED":
            session.commit()
            loaded = session.scalar(
                select(Order)
                .options(joinedload(Order.items), joinedload(Order.restaurant))
                .where(Order.id == order.id)
            )
            assert loaded is not None
            return build_order_view(loaded, session=session)

        if order.status != "PLACED":
            raise CommerceError(
                "INVALID_STATUS_TRANSITION",
                f"Order cannot be rejected while in status '{order.status}'.",
                status_code=409,
                details={"current_status": order.status},
            )

        now = utc_now()
        order.status = "REJECTED"
        order.rejected_at = now
        order.rejection_reason = cleaned_reason
        order.status_updated_at = now
        order.updated_at = now
        delivery = session.scalar(select(Delivery).where(Delivery.order_id == order.id))
        if delivery is not None and delivery.status in {"PENDING_ASSIGNMENT", "ASSIGNED"}:
            delivery.status = "CANCELLED"
            delivery.updated_at = now
        # Canonical lock order: Order (held) -> Payment(s) -> Refund(s) across ALL captured attempts.
        pending_refund_ids = ensure_refund_obligations_for_order(
            session,
            order=order,
            reason=cleaned_reason,
            initiated_by="restaurant_reject",
            actor=f"restaurant:{restaurant_id}",
        )
        session.commit()
        tracking_bus.publish(order.id, "order_rejected")
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    if pending_refund_ids:
        eff_settings = settings if settings is not None else get_settings()
        for rid in pending_refund_ids:
            dispatch_pending_refund(
                session,
                rid,
                eff_settings,
                razorpay_client=razorpay_client,
                worker_id=f"restaurant_reject:{restaurant_id}",
            )
        tracking_bus.publish(order.id, "refund_updated")

    loaded = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order.id)
    )
    assert loaded is not None
    return build_order_view(loaded, session=session)


def prepare_restaurant_order(
    session: Session,
    restaurant_id: str,
    order_id: uuid.UUID,
) -> OrderView:
    """Move an ACCEPTED order into PREPARING (idempotent if already PREPARING)."""
    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order_id, Order.restaurant_id == restaurant_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Order not found for this restaurant.", status_code=404)
    if order.status == "PREPARING":
        return build_order_view(order, session=session)
    return transition_order_status(session, order_id, "PREPARING")


def reorder_into_fresh_cart(
    session: Session,
    user_id: uuid.UUID,
    order_id: uuid.UUID,
    settings: Settings,
):
    """Rebuild a fresh active cart from a past order through full commerce guardrails.

    Never reuses old confirmation tokens, prices, or payment records.
    """
    from app.commerce.cart import add_to_cart, view_cart
    from app.delivery.schemas import ReorderResult, SkippedReorderItem

    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.restaurant))
        .where(Order.id == order_id, Order.user_id == user_id)
    )
    if order is None:
        raise CommerceError("NOT_FOUND", "Order not found", status_code=404)

    added_count = 0
    skipped: list[SkippedReorderItem] = []
    replace_next = True  # Fresh cart for reorder

    for item in order.items:
        if not item.dish_id:
            skipped.append(
                SkippedReorderItem(
                    dish_id=None,
                    dish_name=item.dish_name_snapshot,
                    reason="Dish is no longer available in the catalogue.",
                )
            )
            continue
        try:
            add_to_cart(
                session,
                user_id,
                settings,
                dish_id=item.dish_id,
                quantity=min(50, max(1, item.quantity)),
                replace_cart=replace_next,
            )
            added_count += 1
            replace_next = False
        except CommerceError as exc:
            skipped.append(
                SkippedReorderItem(
                    dish_id=item.dish_id,
                    dish_name=item.dish_name_snapshot,
                    reason=exc.message,
                )
            )

    fresh_cart = view_cart(session, user_id, settings)
    return ReorderResult(cart=fresh_cart, added_count=added_count, skipped_items=skipped)
