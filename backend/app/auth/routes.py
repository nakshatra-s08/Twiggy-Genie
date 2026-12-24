"""Authentication HTTP routes (/api/auth/*)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.auth.rate_limit import check_db_rate_limit, get_client_ip
from app.auth.schemas import AuthResponse, LoginRequest, MeResponse, SignupRequest, UserResponse
from app.auth.service import (
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    login_user,
    signup_user,
)
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User
from app.services.profile import ProfileNotFoundError, build_profile_response, get_user_profile

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


@router.post(
    "/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user and create their profile",
)
def signup(
    payload: SignupRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthResponse:
    if settings.auth_rate_limit_enabled:
        allowed, retry_after = check_db_rate_limit(
            db,
            bucket="auth_signup",
            client_key=get_client_ip(request, settings),
            max_requests=settings.signup_rate_limit_per_minute,
            window_seconds=60.0,
        )
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many signup attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )
    try:
        token, user = signup_user(db, payload, settings)
    except EmailAlreadyExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    return AuthResponse(
        access_token=token,
        user=UserResponse.model_validate(user),
        profile=build_profile_response(user, user.profile),
    )


@router.post(
    "/login",
    response_model=AuthResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate with email and password",
)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthResponse:
    if settings.auth_rate_limit_enabled:
        allowed, retry_after = check_db_rate_limit(
            db,
            bucket="auth_login",
            client_key=get_client_ip(request, settings),
            max_requests=settings.login_rate_limit_per_minute,
            window_seconds=60.0,
        )
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )
    try:
        token, user = login_user(db, payload, settings)
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    return AuthResponse(
        access_token=token,
        user=UserResponse.model_validate(user),
        profile=build_profile_response(user, user.profile),
    )


@router.get(
    "/me",
    response_model=MeResponse,
    status_code=status.HTTP_200_OK,
    summary="Get the currently authenticated user and profile",
)
def me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MeResponse:
    try:
        profile = get_user_profile(db, current_user)
    except ProfileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    return MeResponse(
        user=UserResponse.model_validate(current_user),
        profile=profile,
    )
