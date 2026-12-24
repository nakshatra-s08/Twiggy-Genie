"""FastAPI authentication dependencies."""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth.security import TokenVerificationError, decode_access_token
from app.commerce.confirmation import ensure_utc
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User, utc_now

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User:
    """Resolve and return the authenticated active user from the Bearer JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization Bearer header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        payload = decode_access_token(credentials.credentials, settings)
    except TokenVerificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id = uuid.UUID(payload["sub"])
    user = db.scalar(
        select(User).options(joinedload(User.profile)).where(User.id == user_id)
    )
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user no longer exists or is inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if user.is_eval and (
        user.eval_expires_at is None or ensure_utc(user.eval_expires_at) <= utc_now()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Evaluation account has expired",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


def get_optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> User | None:
    """Return authenticated user if Bearer token is provided; validate strictly if present."""
    if credentials is None:
        return None
    return get_current_user(credentials=credentials, db=db, settings=settings)


def require_restaurant_operator(
    current_user: User = Depends(get_current_user),
) -> User:
    """Require an authenticated restaurant operator linked to a specific restaurant."""
    if current_user.role != "restaurant_operator" or not current_user.restaurant_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Restaurant operator privileges required",
        )
    return current_user


def require_delivery_operator(
    current_user: User = Depends(get_current_user),
) -> User:
    """Require an authenticated delivery operations user."""
    if current_user.role != "delivery_operator":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Delivery operator privileges required",
        )
    return current_user
