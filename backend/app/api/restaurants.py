"""Restaurant search and menu HTTP routes (/api/restaurants)."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth.dependencies import get_optional_current_user
from app.commerce.catalogue import get_menu, search_restaurants
from app.commerce.schemas import DietType, MenuResult, SearchRestaurantsResult
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User

router = APIRouter(prefix="/api/restaurants", tags=["Restaurants"])


@router.get(
    "",
    response_model=SearchRestaurantsResult,
    summary="Search restaurants with dietary, allergen, price, rating, ETA, and open filters",
)
def list_restaurants(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None),
    query: str | None = Query(default=None),
    diet: DietType | None = Query(default=None),
    vegetarian_only: bool = Query(default=False),
    exclude_allergens: list[str] | None = Query(default=None),
    max_price: Decimal | None = Query(default=None, gt=0),
    max_price_band: int | None = Query(default=None, ge=1, le=4),
    min_rating: Decimal | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, gt=0),
    open_only: bool = Query(default=True),
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SearchRestaurantsResult:
    profile = current_user.profile if current_user is not None else None
    return search_restaurants(
        db,
        settings,
        profile=profile,
        city=city,
        cuisine=cuisine,
        query=query,
        diet=diet,
        vegetarian_only=vegetarian_only,
        exclude_allergens=exclude_allergens,
        max_price=max_price,
        max_price_band=max_price_band,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        open_only=open_only,
        limit=limit,
    )


@router.get(
    "/{restaurant_id}/menu",
    response_model=MenuResult,
    summary="Retrieve menu dishes for a restaurant using its original dataset ID",
)
def read_restaurant_menu(
    restaurant_id: str,
    diet: DietType | None = Query(default=None),
    exclude_allergens: list[str] | None = Query(default=None),
    max_price: Decimal | None = Query(default=None, gt=0),
    min_rating: Decimal | None = Query(default=None, ge=0, le=5),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, gt=0),
    query: str | None = Query(default=None),
    include_ineligible: bool = Query(default=False),
    current_user: User | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MenuResult:
    profile = current_user.profile if current_user is not None else None
    return get_menu(
        db,
        settings,
        restaurant_id=restaurant_id,
        profile=profile,
        diet=diet,
        exclude_allergens=exclude_allergens,
        max_price=max_price,
        min_rating=min_rating,
        min_spice=min_spice,
        max_spice=max_spice,
        max_eta_minutes=max_eta_minutes,
        query=query,
        include_ineligible=include_ineligible,
    )
