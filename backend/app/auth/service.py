"""Authentication and evaluation-user provisioning service logic."""

from __future__ import annotations

import secrets
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.schemas import EvalTokenRequest, LoginRequest, SignupRequest
from app.auth.security import create_access_token, hash_password, verify_password
from app.config import Settings
from app.database.models import User, UserProfile


class EmailAlreadyExistsError(ValueError):
    """Raised when registering with an already-taken email address."""


class InvalidCredentialsError(ValueError):
    """Raised when login credentials are invalid or the account is inactive."""


def signup_user(session: Session, payload: SignupRequest, settings: Settings) -> tuple[str, User]:
    """Create a new user and profile atomically and return (jwt, user)."""
    existing = session.scalar(select(User.id).where(User.email == payload.email))
    if existing is not None:
        raise EmailAlreadyExistsError("An account with this email already exists")

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        is_active=True,
        is_eval=False,
    )
    profile = UserProfile(
        user=user,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        address=payload.address,
        latitude=payload.latitude,
        longitude=payload.longitude,
        default_budget=payload.default_budget,
    )

    try:
        session.add(user)
        session.add(profile)
        session.commit()
        session.refresh(user)
    except IntegrityError as exc:
        session.rollback()
        raise EmailAlreadyExistsError("An account with this email already exists") from exc
    except Exception:
        session.rollback()
        raise

    token = create_access_token(user_id=user.id, settings=settings, is_eval=False)
    return token, user


def login_user(session: Session, payload: LoginRequest, settings: Settings) -> tuple[str, User]:
    """Authenticate an existing user and return (jwt, user)."""
    user = session.scalar(select(User).where(User.email == payload.email))
    if user is None or not user.is_active:
        raise InvalidCredentialsError("Invalid email or password")

    if not verify_password(payload.password, user.password_hash):
        raise InvalidCredentialsError("Invalid email or password")

    token = create_access_token(user_id=user.id, settings=settings, is_eval=user.is_eval)
    return token, user


def create_eval_user_token(
    session: Session, payload: EvalTokenRequest, settings: Settings
) -> tuple[str, User]:
    """Provision a fresh isolated evaluation user and profile and return (jwt, user)."""
    unique_suffix = uuid.uuid4().hex
    synthetic_email = f"eval-{unique_suffix}@eval.twiggy-genie.local"
    random_secret = secrets.token_urlsafe(32)

    user = User(
        email=synthetic_email,
        password_hash=hash_password(random_secret),
        full_name=f"Eval User {unique_suffix[:8]}",
        is_active=True,
        is_eval=True,
    )
    profile = UserProfile(
        user=user,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        address=None,
        latitude=None,
        longitude=None,
        default_budget=payload.budget,
    )

    try:
        session.add(user)
        session.add(profile)
        session.commit()
        session.refresh(user)
    except Exception:
        session.rollback()
        raise

    token = create_access_token(user_id=user.id, settings=settings, is_eval=True)
    return token, user
