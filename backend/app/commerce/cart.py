"""User-scoped shopping cart management with server-side guardrails and confirmation invalidation."""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.commerce.catalogue import build_restaurant_summary, format_eta_note
from app.commerce.confirmation import invalidate_user_confirmations, money
from app.commerce.errors import CommerceError
from app.commerce.eta import estimate_delivery
from app.commerce.guardrails import check_dish_eligibility, is_restaurant_open
from app.commerce.schemas import CartItemView, CartView
from app.config import Settings
from app.database.models import Cart, CartItem, Dish, Restaurant, UserProfile, utc_now


def _lock_clause(session: Session):
    """Apply SELECT ... FOR UPDATE on PostgreSQL to serialize concurrent mutations."""
    return session.get_bind().dialect.name == "postgresql"


def _get_user_profile_or_error(session: Session, user_id: uuid.UUID) -> UserProfile:
    profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    if profile is None:
        raise CommerceError("NOT_FOUND", "User profile not found", status_code=404)
    return profile


def get_active_cart(
    session: Session, user_id: uuid.UUID, *, for_update: bool = False
) -> Cart | None:
    """Fetch the user's single ACTIVE cart, optionally locked for update."""
    stmt = (
        select(Cart)
        .where(Cart.user_id == user_id, Cart.status == "ACTIVE")
        .options(
            joinedload(Cart.restaurant),
            joinedload(Cart.items).joinedload(CartItem.dish),
        )
        .execution_options(populate_existing=True)
    )
    if for_update and _lock_clause(session):
        stmt = select(Cart).where(Cart.user_id == user_id, Cart.status == "ACTIVE").with_for_update()
        cart = session.scalar(stmt)
        if cart is not None:
            session.refresh(cart, attribute_names=["items", "restaurant"])
            for item in cart.items:
                session.refresh(item, attribute_names=["dish"])
        return cart
    return session.scalar(stmt)


def get_or_create_active_cart(session: Session, user_id: uuid.UUID) -> Cart:
    """Return the user's ACTIVE cart, creating one atomically if absent."""
    cart = get_active_cart(session, user_id, for_update=True)
    if cart is not None:
        return cart

    new_cart = Cart(user_id=user_id, restaurant_id=None, status="ACTIVE", version=1)
    try:
        session.add(new_cart)
        session.flush()
    except IntegrityError:
        session.rollback()
        existing = get_active_cart(session, user_id, for_update=True)
        if existing is not None:
            return existing
        raise
    return new_cart


def build_cart_view(
    cart: Cart | None,
    *,
    profile: UserProfile,
    settings: Settings,
) -> CartView:
    """Serialize cart with live dietary/allergen revalidation and server-computed totals."""
    if cart is None or not cart.items:
        return CartView(
            cart_id=cart.id if cart is not None else None,
            restaurant=None,
            items=[],
            subtotal=money(0),
            delivery_fee=money(0),
            total=money(0),
            eta_minutes=None,
            eta_is_approximate=None,
            eta_note=None,
            warnings=[],
        )

    restaurant = cart.restaurant
    items_view: list[CartItemView] = []
    subtotal = money(0)
    warnings: list[str] = []
    max_prep = 0

    for item in cart.items:
        dish = item.dish
        live_price = money(dish.price)
        line_total = money(live_price * item.quantity)
        subtotal = money(subtotal + line_total)
        max_prep = max(max_prep, dish.prep_minutes)

        elig = check_dish_eligibility(
            dish,
            diet=profile.diet,
            prohibited_allergens=profile.allergens,
        )
        if not elig.eligible:
            warnings.append(
                f"Dish '{dish.name}' ({dish.id}) is no longer eligible: {'; '.join(elig.reasons)}"
            )
        if live_price != money(item.unit_price):
            warnings.append(
                f"Price changed for '{dish.name}' ({dish.id}): was ₹{money(item.unit_price)}, now ₹{live_price}."
            )

        items_view.append(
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
                unit_price=live_price,
                line_total=line_total,
                eligible=elig.eligible,
                ineligibility_reasons=elig.reasons,
            )
        )

    delivery_fee = money(settings.delivery_fee_inr)
    total = money(subtotal + delivery_fee)

    eta_est = None
    rest_summary = None
    if restaurant is not None:
        if not is_restaurant_open(restaurant):
            warnings.append(
                f"Restaurant '{restaurant.name}' ({restaurant.id}) is closed and cannot accept orders."
            )
        eta_est = estimate_delivery(
            restaurant=restaurant,
            prep_minutes=max_prep,
            settings=settings,
            profile=profile,
            fallback_city=restaurant.city,
        )
        if eta_est is not None and eta_est.is_approximate:
            warnings.append(
                "Delivery ETA is approximate using city-centre fallback coordinates; not guaranteed."
            )
        rest_summary = build_restaurant_summary(
            restaurant,
            distance_km=eta_est.distance_km if eta_est else None,
            min_prep_minutes=max_prep,
            travel_minutes=eta_est.travel_minutes if eta_est else None,
            eta_minutes=eta_est.eta_minutes if eta_est else None,
            eta_is_approximate=eta_est.is_approximate if eta_est else None,
        )

    if profile.default_budget is not None and total > money(profile.default_budget):
        warnings.append(
            f"Cart total ₹{total} exceeds your default budget of ₹{money(profile.default_budget)}."
        )
    if total > money(settings.high_value_threshold_inr):
        warnings.append(
            f"Cart total ₹{total} exceeds ₹{money(settings.high_value_threshold_inr)}; "
            "an additional explicit high-value confirmation will be required before placing this order."
        )

    return CartView(
        cart_id=cart.id,
        restaurant=rest_summary,
        items=items_view,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=total,
        eta_minutes=eta_est.eta_minutes if eta_est else None,
        eta_is_approximate=eta_est.is_approximate if eta_est else None,
        eta_note=format_eta_note(eta_est.is_approximate if eta_est else None),
        warnings=warnings,
    )


def view_cart(session: Session, user_id: uuid.UUID, settings: Settings) -> CartView:
    """Return the authenticated user's current cart with live validation."""
    profile = _get_user_profile_or_error(session, user_id)
    cart = get_active_cart(session, user_id)
    return build_cart_view(cart, profile=profile, settings=settings)


def add_to_cart(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    dish_id: str,
    quantity: int,
    replace_cart: bool = False,
) -> CartView:
    """Add a validated dish to the user's single-restaurant active cart."""
    if quantity < 1 or quantity > 50:
        raise CommerceError(
            "INVALID_QUANTITY",
            "Quantity must be an integer between 1 and 50",
            status_code=422,
        )

    profile = _get_user_profile_or_error(session, user_id)
    dish = session.scalar(
        select(Dish).options(joinedload(Dish.restaurant)).where(Dish.id == dish_id.strip())
    )
    if dish is None:
        raise CommerceError("NOT_FOUND", f"Dish '{dish_id}' was not found", status_code=404)

    restaurant: Restaurant = dish.restaurant
    if not is_restaurant_open(restaurant):
        raise CommerceError(
            "RESTAURANT_CLOSED",
            f"Restaurant '{restaurant.name}' ({restaurant.id}) is closed and cannot accept orders.",
            status_code=409,
        )

    elig = check_dish_eligibility(
        dish,
        diet=profile.diet,
        prohibited_allergens=profile.allergens,
    )
    if not elig.eligible:
        code = "ALLERGEN_VIOLATION" if elig.matched_allergens else "DIET_VIOLATION"
        raise CommerceError(
            code,
            f"Cannot add '{dish.name}' ({dish.id}): {'; '.join(elig.reasons)}",
            status_code=422,
            details={"dish_id": dish.id, "reasons": elig.reasons, "allergens": elig.matched_allergens},
        )

    try:
        cart = get_or_create_active_cart(session, user_id)

        if (
            cart.restaurant_id is not None
            and cart.restaurant_id != restaurant.id
            and len(cart.items) > 0
        ):
            if not replace_cart:
                raise CommerceError(
                    "DIFFERENT_RESTAURANT",
                    f"Your cart already contains items from restaurant '{cart.restaurant_id}'. "
                    f"Set replace_cart=true to switch to '{restaurant.id}'.",
                    status_code=409,
                    details={
                        "current_restaurant_id": cart.restaurant_id,
                        "requested_restaurant_id": restaurant.id,
                    },
                )
            for old_item in list(cart.items):
                session.delete(old_item)
            session.flush()
            cart.restaurant_id = restaurant.id
            session.expire(cart, ["items", "restaurant"])

        if cart.restaurant_id is None:
            cart.restaurant_id = restaurant.id

        existing_item = session.scalar(
            select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
        )
        server_price = money(dish.price)
        if existing_item is not None:
            new_qty = existing_item.quantity + quantity
            if new_qty > 50:
                raise CommerceError(
                    "INVALID_QUANTITY",
                    "Total quantity for a single dish in the cart cannot exceed 50",
                    status_code=422,
                )
            existing_item.quantity = new_qty
            existing_item.unit_price = server_price
            existing_item.updated_at = utc_now()
        else:
            session.add(
                CartItem(
                    cart_id=cart.id,
                    dish_id=dish.id,
                    quantity=quantity,
                    unit_price=server_price,
                )
            )

        cart.version += 1
        cart.updated_at = utc_now()
        invalidate_user_confirmations(session, user_id, cart_id=cart.id)
        session.commit()
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    refreshed = get_active_cart(session, user_id)
    return build_cart_view(refreshed, profile=profile, settings=settings)


def update_cart_item(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    item_id: uuid.UUID,
    quantity: int,
) -> CartView:
    """Update quantity for an item in the authenticated user's active cart."""
    if quantity < 1 or quantity > 50:
        raise CommerceError(
            "INVALID_QUANTITY",
            "Quantity must be an integer between 1 and 50",
            status_code=422,
        )

    profile = _get_user_profile_or_error(session, user_id)
    try:
        cart = get_active_cart(session, user_id, for_update=True)
        if cart is None:
            raise CommerceError("NOT_FOUND", "Cart item not found", status_code=404)

        item = next((ci for ci in cart.items if ci.id == item_id), None)
        if item is None:
            raise CommerceError("NOT_FOUND", "Cart item not found", status_code=404)

        dish = item.dish
        elig = check_dish_eligibility(
            dish,
            diet=profile.diet,
            prohibited_allergens=profile.allergens,
        )
        if not elig.eligible:
            code = "ALLERGEN_VIOLATION" if elig.matched_allergens else "DIET_VIOLATION"
            raise CommerceError(
                code,
                f"Cannot keep '{dish.name}' ({dish.id}): {'; '.join(elig.reasons)}",
                status_code=422,
            )

        item.quantity = quantity
        item.unit_price = money(dish.price)
        item.updated_at = utc_now()
        cart.version += 1
        cart.updated_at = utc_now()
        invalidate_user_confirmations(session, user_id, cart_id=cart.id)
        session.commit()
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    refreshed = get_active_cart(session, user_id)
    return build_cart_view(refreshed, profile=profile, settings=settings)


def remove_cart_item(
    session: Session,
    user_id: uuid.UUID,
    settings: Settings,
    *,
    item_id: uuid.UUID,
) -> CartView:
    """Remove an item from the authenticated user's active cart and invalidate confirmations."""
    profile = _get_user_profile_or_error(session, user_id)
    try:
        cart = get_active_cart(session, user_id, for_update=True)
        if cart is None:
            raise CommerceError("NOT_FOUND", "Cart item not found", status_code=404)

        item = next((ci for ci in cart.items if ci.id == item_id), None)
        if item is None:
            raise CommerceError("NOT_FOUND", "Cart item not found", status_code=404)

        session.delete(item)
        session.flush()
        remaining = [ci for ci in cart.items if ci.id != item_id]
        if not remaining:
            cart.restaurant_id = None
        cart.version += 1
        cart.updated_at = utc_now()
        invalidate_user_confirmations(session, user_id, cart_id=cart.id)
        session.commit()
    except CommerceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise

    refreshed = get_active_cart(session, user_id)
    return build_cart_view(refreshed, profile=profile, settings=settings)
