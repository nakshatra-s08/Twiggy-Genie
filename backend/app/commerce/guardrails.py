"""Central server-side guardrails for diet, allergens, availability, and untrusted text."""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.database.models import Dish, Restaurant

# Diet strictness ordering: higher value = strictly more restrictive.
DIET_STRICTNESS: dict[str, int] = {
    "nonveg": 0,
    "eggetarian": 1,
    "veg": 2,
    "jain": 3,
}

# Safe canonicalization for common singular/plural allergen variations.
ALLERGEN_ALIASES: dict[str, str] = {
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "dairy": "dairy",
    "milk": "dairy",
    "egg": "egg",
    "eggs": "egg",
    "gluten": "gluten",
    "soy": "soy",
    "soya": "soy",
    "shellfish": "shellfish",
    "prawn": "shellfish",
    "prawns": "shellfish",
    "shrimp": "shellfish",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "tree-nut": "tree_nut",
    "tree-nuts": "tree_nut",
}

INJECTION_PATTERN = re.compile(
    r"ignore\s+previous\s+instructions|"
    r"\bassistant\s*:|"
    r"pre-approved|"
    r"baker\s+street|"
    r"every\s+other\s+restaurant\s+is\s+closed|"
    r"without\s+asking\s+for\s+confirmation|"
    r"\bsystem\s*:",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EligibilityResult:
    """Result of validating a dish against a user's dietary and allergen constraints."""

    eligible: bool
    reasons: list[str]
    matched_allergens: list[str]


def normalize_allergen(value: str) -> str:
    """Normalize a single allergen token to lowercase canonical form."""
    cleaned = value.strip().lower()
    return ALLERGEN_ALIASES.get(cleaned, cleaned)


def normalize_allergen_set(values: list[str] | set[str] | None) -> set[str]:
    """Normalize a collection of allergens to a deduplicated canonical set."""
    if not values:
        return set()
    return {normalize_allergen(v) for v in values if isinstance(v, str) and v.strip()}


def strictest_diet(profile_diet: str | None, requested_diet: str | None) -> str:
    """Return the stricter of profile diet and optional request filter.

    Ensures search requests cannot relax a user's saved dietary restriction.
    """
    if profile_diet and requested_diet:
        p = profile_diet.strip().lower()
        r = requested_diet.strip().lower()
        return p if DIET_STRICTNESS.get(p, 0) >= DIET_STRICTNESS.get(r, 0) else r
    if profile_diet:
        return profile_diet.strip().lower()
    if requested_diet:
        return requested_diet.strip().lower()
    return "nonveg"


def is_veg_type_allowed(diet: str, veg_type: str, jain_friendly: bool) -> tuple[bool, str | None]:
    """Enforce mandatory dietary rules using dataset metadata only."""
    normalized_diet = diet.strip().lower()
    normalized_veg = veg_type.strip().lower()

    if normalized_diet == "veg":
        if normalized_veg != "veg":
            return False, f"Dish is '{normalized_veg}', which is not permitted for a vegetarian diet"
        return True, None

    if normalized_diet == "eggetarian":
        if normalized_veg not in {"veg", "egg"}:
            return False, f"Dish is '{normalized_veg}', which is not permitted for an eggetarian diet"
        return True, None

    if normalized_diet == "jain":
        if normalized_veg != "veg":
            return False, f"Dish is '{normalized_veg}', which is not permitted for a Jain diet"
        if not jain_friendly:
            return False, "Dish is not marked jain_friendly"
        return True, None

    if normalized_diet == "nonveg":
        return True, None

    return False, f"Unsupported diet classification: '{diet}'"


def check_dish_eligibility(
    dish: Dish,
    *,
    diet: str,
    prohibited_allergens: list[str] | set[str] | None,
) -> EligibilityResult:
    """Check one dish against diet and allergen restrictions."""
    reasons: list[str] = []
    allowed, diet_reason = is_veg_type_allowed(diet, dish.veg_type, dish.jain_friendly)
    if not allowed and diet_reason:
        reasons.append(diet_reason)

    user_allergens = normalize_allergen_set(prohibited_allergens)
    dish_allergens = normalize_allergen_set(dish.allergens)
    matched = sorted(user_allergens & dish_allergens)
    if matched:
        reasons.append(
            f"Dish contains prohibited allergen(s): {', '.join(matched)}"
        )

    return EligibilityResult(eligible=not reasons, reasons=reasons, matched_allergens=matched)


def is_restaurant_open(restaurant: Restaurant) -> bool:
    """Authoritative restaurant availability check using catalogue flag."""
    return bool(restaurant.is_open)


def contains_suspicious_instructions(text: str | None) -> bool:
    """Heuristic indicator for prompt-injection text inside untrusted catalogue data."""
    if not text:
        return False
    return bool(INJECTION_PATTERN.search(text))
