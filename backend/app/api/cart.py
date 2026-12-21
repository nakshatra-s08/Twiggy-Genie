"""Authenticated cart management HTTP routes (/api/cart)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.commerce.cart import add_to_cart, remove_cart_item, update_cart_item, view_cart
from app.commerce.schemas import AddToCartRequest, CartView, UpdateCartItemRequest
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User

router = APIRouter(prefix="/api/cart", tags=["Cart"])


@router.get(
    "",
    response_model=CartView,
    summary="View the authenticated user's active cart with live validation",
)
def read_cart(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CartView:
    return view_cart(db, current_user.id, settings)


@router.post(
    "/items",
    response_model=CartView,
    status_code=status.HTTP_201_CREATED,
    summary="Add a dish to the authenticated user's cart",
)
def add_item(
    payload: AddToCartRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CartView:
    return add_to_cart(
        db,
        current_user.id,
        settings,
        dish_id=payload.dish_id,
        quantity=payload.quantity,
        replace_cart=payload.replace_cart,
    )


@router.patch(
    "/items/{item_id}",
    response_model=CartView,
    summary="Update quantity of an item in the authenticated user's cart",
)
def patch_item(
    item_id: uuid.UUID,
    payload: UpdateCartItemRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CartView:
    return update_cart_item(
        db,
        current_user.id,
        settings,
        item_id=item_id,
        quantity=payload.quantity,
    )


@router.delete(
    "/items/{item_id}",
    response_model=CartView,
    summary="Remove an item from the authenticated user's cart",
)
def delete_item(
    item_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> CartView:
    return remove_cart_item(db, current_user.id, settings, item_id=item_id)
