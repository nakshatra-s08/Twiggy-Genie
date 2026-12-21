"""User-scoped profile retrieval and update service."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.schemas import ProfileResponse, ProfileUpdateRequest
from app.commerce.confirmation import invalidate_user_confirmations
from app.database.models import User, UserProfile


class ProfileNotFoundError(LookupError):
    """Raised when an authenticated user's profile record is missing."""


def build_profile_response(user: User, profile: UserProfile) -> ProfileResponse:
    """Map ORM user + profile to API response schema."""
    return ProfileResponse(
        id=profile.id,
        user_id=profile.user_id,
        full_name=user.full_name,
        diet=profile.diet,  # type: ignore[arg-type]
        allergens=list(profile.allergens or []),
        city=profile.city,
        address=profile.address,
        latitude=profile.latitude,
        longitude=profile.longitude,
        default_budget=profile.default_budget,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def get_user_profile(session: Session, user: User) -> ProfileResponse:
    """Retrieve the authenticated user's own profile."""
    profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile is None:
        raise ProfileNotFoundError("User profile not found")
    return build_profile_response(user, profile)


def update_user_profile(
    session: Session, user: User, payload: ProfileUpdateRequest
) -> ProfileResponse:
    """Update only the authenticated user's own profile fields atomically."""
    profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile is None:
        raise ProfileNotFoundError("User profile not found")

    fields_set = payload.model_fields_set
    should_invalidate_confirmations = bool(
        fields_set & {"city", "address", "latitude", "longitude", "diet", "allergens"}
    )

    if "full_name" in fields_set and payload.full_name is not None:
        user.full_name = payload.full_name
    if "city" in fields_set and payload.city is not None:
        profile.city = payload.city
    if "address" in fields_set:
        profile.address = payload.address
    if "latitude" in fields_set and "longitude" in fields_set:
        profile.latitude = payload.latitude
        profile.longitude = payload.longitude
    if "diet" in fields_set and payload.diet is not None:
        profile.diet = payload.diet
    if "allergens" in fields_set and payload.allergens is not None:
        profile.allergens = payload.allergens
    if "default_budget" in fields_set:
        profile.default_budget = payload.default_budget

    try:
        session.add(user)
        session.add(profile)
        if should_invalidate_confirmations:
            invalidate_user_confirmations(session, user.id)
        session.commit()
        session.refresh(user)
        session.refresh(profile)
    except Exception:
        session.rollback()
        raise

    return build_profile_response(user, profile)
