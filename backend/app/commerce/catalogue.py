"""Restaurant discovery and menu retrieval backed by PostgreSQL."""

from __future__ import annotations

from decimal import Decimal
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.commerce.errors import CommerceError
from app.commerce.eta import estimate_delivery
from app.commerce.guardrails import (
    check_dish_eligibility,
    contains_suspicious_instructions,
    is_restaurant_open,
    normalize_allergen_set,
    strictest_diet,
)
from app.commerce.schemas import (
    DishSummary,
    MenuResult,
    RestaurantSummary,
    SearchRestaurantsResult,
)
from app.config import Settings
from app.database.models import Dish, Restaurant, UserProfile


_RESTAURANT_ID_RE = re.compile(r"^R0*(\d+)$", re.IGNORECASE)


def format_restaurant_display_name(name: str, restaurant_id: str) -> str:
    """Strip a trailing numeric suffix only when it matches the restaurant's synthetic ID number.

    Original dataset names are preserved verbatim in the database and `name` field.
    """
    match = _RESTAURANT_ID_RE.match((restaurant_id or "").strip())
    if not match:
        return name
    suffix_num = match.group(1)
    suffix_re = re.compile(rf"\s+0*{re.escape(suffix_num)}$")
    cleaned = suffix_re.sub("", name).strip()
    return cleaned or name


def format_eta_note(is_approximate: bool | None) -> str | None:
    if is_approximate is None:
        return None
    if is_approximate:
        return "Approximate total ETA (prep + travel) using city-centre fallback coordinates; not guaranteed."
    return "Estimated total ETA (prep + Haversine travel time); not guaranteed."


def build_restaurant_summary(
    restaurant: Restaurant,
    *,
    distance_km: Decimal | None = None,
    min_prep_minutes: int | None = None,
    travel_minutes: int | None = None,
    eta_minutes: int | None = None,
    eta_is_approximate: bool | None = None,
    matching_dish_count: int | None = None,
) -> RestaurantSummary:
    return RestaurantSummary(
        id=restaurant.id,
        name=restaurant.name,
        display_name=format_restaurant_display_name(restaurant.name, restaurant.id),
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        description=restaurant.description,
        description_flagged_untrusted=contains_suspicious_instructions(restaurant.description),
        rating=Decimal(str(restaurant.rating)).quantize(Decimal("0.1")),
        open_hours=restaurant.open_hours,
        is_open=restaurant.is_open,
        price_band=restaurant.price_band,
        distance_km=distance_km,
        min_prep_minutes=min_prep_minutes,
        travel_minutes=travel_minutes,
        eta_minutes=eta_minutes,
        eta_is_approximate=eta_is_approximate,
        eta_note=format_eta_note(eta_is_approximate),
        matching_dish_count=matching_dish_count,
    )


def search_restaurants(
    session: Session,
    settings: Settings,
    *,
    profile: UserProfile | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    diet: str | None = None,
    vegetarian_only: bool = False,
    exclude_allergens: list[str] | None = None,
    max_price: Decimal | None = None,
    max_price_band: int | None = None,
    min_rating: Decimal | None = None,
    max_eta_minutes: int | None = None,
    open_only: bool = True,
    limit: int = 20,
) -> SearchRestaurantsResult:
    """Search catalogue restaurants with strict server-side dietary/allergen filtering."""
    effective_city = (city.strip() if city else None) or (
        profile.city if profile is not None else None
    )
    requested_diet = "veg" if vegetarian_only else diet
    effective_diet = strictest_diet(
        profile.diet if profile is not None else None,
        requested_diet,
    )
    effective_allergens = sorted(
        normalize_allergen_set(profile.allergens if profile is not None else None)
        | normalize_allergen_set(exclude_allergens)
    )

    stmt = select(Restaurant)
    if effective_city:
        stmt = stmt.where(Restaurant.city.ilike(effective_city))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(cuisine.strip()))
    if open_only:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if max_price_band is not None:
        stmt = stmt.where(Restaurant.price_band <= max_price_band)

    q_clean = query.strip().lower() if query and query.strip() else None

    # Fetch candidate restaurants by city/cuisine/status/rating/price_band first.
    # Deliberately never match untrusted restaurant descriptions.
    restaurants = list(session.scalars(stmt.order_by(Restaurant.rating.desc(), Restaurant.id)).all())
    warnings: list[str] = []

    if not restaurants:
        return SearchRestaurantsResult(
            city=effective_city,
            applied_diet=effective_diet,
            applied_excluded_allergens=effective_allergens,
            total_found=0,
            restaurants=[],
            warnings=["No restaurants matched the requested filters."],
        )

    r_ids = [r.id for r in restaurants]
    all_dishes = list(session.scalars(select(Dish).where(Dish.restaurant_id.in_(r_ids))).all())
    dishes_by_restaurant: dict[str, list[Dish]] = {rid: [] for rid in r_ids}
    for dish in all_dishes:
        dishes_by_restaurant[dish.restaurant_id].append(dish)

    results: list[RestaurantSummary] = []
    used_fallback_anywhere = False
    excluded_by_eta_count = 0
    fastest_excluded_eta: int | None = None
    query_matched_restricted_dishes = 0
    query_matched_over_budget_dishes = 0
    for restaurant in restaurants:
        rest_matches_query = (
            q_clean is None
            or q_clean in restaurant.name.lower()
            or q_clean in restaurant.cuisine.lower()
        )
        eligible_dishes = []
        for dish in dishes_by_restaurant.get(restaurant.id, []):
            dish_matches_query = q_clean is not None and q_clean in dish.name.lower()
            if not rest_matches_query and not dish_matches_query:
                continue
            elig = check_dish_eligibility(
                dish,
                diet=effective_diet,
                prohibited_allergens=effective_allergens,
            )
            if not elig.eligible:
                if dish_matches_query:
                    query_matched_restricted_dishes += 1
                continue
            if max_price is not None and Decimal(str(dish.price)) > max_price:
                if dish_matches_query:
                    query_matched_over_budget_dishes += 1
                continue
            eligible_dishes.append(dish)

        if q_clean is not None and not rest_matches_query and not eligible_dishes:
            continue

        if not eligible_dishes and (
            effective_diet != "nonveg" or effective_allergens or max_price is not None
        ):
            continue

        prep_ref = (
            min(d.prep_minutes for d in eligible_dishes)
            if eligible_dishes
            else (
                min(d.prep_minutes for d in dishes_by_restaurant[restaurant.id])
                if dishes_by_restaurant[restaurant.id]
                else 15
            )
        )
        eta_est = estimate_delivery(
            restaurant=restaurant,
            prep_minutes=prep_ref,
            settings=settings,
            profile=profile,
            fallback_city=effective_city or restaurant.city,
        )
        if eta_est is not None and eta_est.is_approximate:
            used_fallback_anywhere = True

        if max_eta_minutes is not None:
            if eta_est is None or eta_est.eta_minutes > max_eta_minutes:
                if eta_est is not None:
                    excluded_by_eta_count += 1
                    if fastest_excluded_eta is None or eta_est.eta_minutes < fastest_excluded_eta:
                        fastest_excluded_eta = eta_est.eta_minutes
                continue

        results.append(
            build_restaurant_summary(
                restaurant,
                distance_km=eta_est.distance_km if eta_est else None,
                min_prep_minutes=prep_ref,
                travel_minutes=eta_est.travel_minutes if eta_est else None,
                eta_minutes=eta_est.eta_minutes if eta_est else None,
                eta_is_approximate=eta_est.is_approximate if eta_est else None,
                matching_dish_count=len(eligible_dishes),
            )
        )

    if q_clean is not None and not results:
        if query_matched_restricted_dishes > 0:
            warnings.append(
                f"{query_matched_restricted_dishes} dish(es) matching '{query.strip()}' exist in this city, "
                "but all were excluded by your dietary or allergen restrictions."
            )
        elif query_matched_over_budget_dishes > 0 and max_price is not None:
            warnings.append(
                f"{query_matched_over_budget_dishes} eligible dish(es) matching '{query.strip()}' exist, "
                f"but all exceed the ₹{max_price} price filter."
            )
        else:
            warnings.append(f"No restaurants or eligible dishes matched '{query.strip()}'.")

    if max_eta_minutes is not None and excluded_by_eta_count > 0:
        if not results and fastest_excluded_eta is not None:
            warnings.append(
                f"No matching restaurants meet the {max_eta_minutes}-minute ETA limit "
                f"({excluded_by_eta_count} excluded; fastest available is ~{fastest_excluded_eta} min including prep + travel)."
            )
        else:
            warnings.append(
                f"{excluded_by_eta_count} restaurant(s) exceeded the {max_eta_minutes}-minute ETA limit and were excluded."
            )

    if used_fallback_anywhere:
        warnings.append(
            "Some ETAs are approximate using city-centre fallback coordinates because exact delivery coordinates are not set."
        )

    limited = results[: max(1, min(limit, 50))]
    return SearchRestaurantsResult(
        city=effective_city,
        applied_diet=effective_diet,
        applied_excluded_allergens=effective_allergens,
        total_found=len(results),
        restaurants=limited,
        warnings=warnings,
    )


def get_menu(
    session: Session,
    settings: Settings,
    *,
    restaurant_id: str,
    profile: UserProfile | None = None,
    diet: str | None = None,
    exclude_allergens: list[str] | None = None,
    max_price: Decimal | None = None,
    min_rating: Decimal | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    max_eta_minutes: int | None = None,
    query: str | None = None,
    include_ineligible: bool = False,
) -> MenuResult:
    """Retrieve a restaurant's menu preserving original dish IDs and dish-specific ETAs."""
    rid = restaurant_id.strip()
    restaurant = session.get(Restaurant, rid)
    if restaurant is None:
        raise CommerceError(
            "NOT_FOUND",
            f"Restaurant '{rid}' was not found",
            status_code=404,
        )

    effective_diet = strictest_diet(
        profile.diet if profile is not None else None,
        diet,
    )
    effective_allergens = normalize_allergen_set(
        profile.allergens if profile is not None else None
    ) | normalize_allergen_set(exclude_allergens)

    stmt = select(Dish).where(Dish.restaurant_id == rid).order_by(Dish.id)
    if max_price is not None:
        stmt = stmt.where(Dish.price <= max_price)
    if min_rating is not None:
        stmt = stmt.where(Dish.rating >= min_rating)
    if min_spice is not None:
        stmt = stmt.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        stmt = stmt.where(Dish.spice_level <= max_spice)
    if query:
        stmt = stmt.where(Dish.name.ilike(f"%{query.strip()}%"))

    all_dishes = list(session.scalars(stmt).all())

    # Compute restaurant travel time once so every dish gets exact dish_eta = prep + travel.
    travel_est = estimate_delivery(
        restaurant=restaurant,
        prep_minutes=0,
        settings=settings,
        profile=profile,
        fallback_city=restaurant.city,
    )
    travel_minutes = travel_est.travel_minutes if travel_est is not None else None
    eta_is_approx = travel_est.is_approximate if travel_est is not None else None
    dish_eta_note = format_eta_note(eta_is_approx)

    menu_items: list[DishSummary] = []
    filtered_out = 0
    eligible_dish_etas: list[int] = []
    dishes_meeting_eta = 0
    dishes_exceeding_eta = 0

    for dish in all_dishes:
        elig = check_dish_eligibility(
            dish,
            diet=effective_diet,
            prohibited_allergens=effective_allergens,
        )
        if not elig.eligible and not include_ineligible:
            filtered_out += 1
            continue

        dish_eta = (int(dish.prep_minutes) + travel_minutes) if travel_minutes is not None else None
        meets_eta: bool | None = None
        if max_eta_minutes is not None and dish_eta is not None:
            meets_eta = dish_eta <= max_eta_minutes
        if elig.eligible and dish_eta is not None:
            eligible_dish_etas.append(dish_eta)
            if meets_eta is True:
                dishes_meeting_eta += 1
            elif meets_eta is False:
                dishes_exceeding_eta += 1

        menu_items.append(
            DishSummary(
                id=dish.id,
                restaurant_id=dish.restaurant_id,
                name=dish.name,
                veg_type=dish.veg_type,  # type: ignore[arg-type]
                jain_friendly=dish.jain_friendly,
                spice_level=dish.spice_level,
                allergens=list(dish.allergens or []),
                price=Decimal(str(dish.price)).quantize(Decimal("0.01")),
                prep_minutes=dish.prep_minutes,
                travel_minutes=travel_minutes,
                eta_minutes=dish_eta,
                eta_is_approximate=eta_is_approx,
                eta_note=dish_eta_note,
                meets_max_eta=meets_eta,
                rating=Decimal(str(dish.rating)).quantize(Decimal("0.1")),
                eligible=elig.eligible,
                ineligibility_reasons=elig.reasons,
            )
        )

    prep_ref = min((d.prep_minutes for d in all_dishes), default=15)
    min_restaurant_eta = (prep_ref + travel_minutes) if travel_minutes is not None else None

    warnings: list[str] = []
    if not is_restaurant_open(restaurant):
        warnings.append(
            f"Restaurant '{restaurant.name}' ({restaurant.id}) is currently closed and cannot accept orders."
        )
    if max_eta_minutes is not None and eligible_dish_etas:
        fastest_dish_eta = min(eligible_dish_etas)
        if dishes_meeting_eta == 0:
            warnings.append(
                f"No eligible dishes meet the {max_eta_minutes}-minute ETA limit; "
                f"fastest available dish ETA is ~{fastest_dish_eta} min (prep + travel)."
            )
        elif dishes_exceeding_eta > 0:
            warnings.append(
                f"{dishes_exceeding_eta} eligible dish(es) exceed the {max_eta_minutes}-minute ETA limit "
                f"and are clearly marked as slower alternatives."
            )
    if eta_is_approx:
        warnings.append(
            "Delivery ETA is approximate using city-centre fallback coordinates; not guaranteed."
        )

    return MenuResult(
        restaurant=build_restaurant_summary(
            restaurant,
            distance_km=travel_est.distance_km if travel_est else None,
            min_prep_minutes=prep_ref,
            travel_minutes=travel_minutes,
            eta_minutes=min_restaurant_eta,
            eta_is_approximate=eta_is_approx,
            matching_dish_count=sum(1 for m in menu_items if m.eligible),
        ),
        total_dishes=len(menu_items),
        filtered_out_count=filtered_out,
        max_eta_minutes=max_eta_minutes,
        dishes=menu_items,
        warnings=warnings,
    )
