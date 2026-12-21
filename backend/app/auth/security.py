"""Password hashing (Argon2id) and signed JWT utilities."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jwt import InvalidTokenError

from app.config import Settings

_password_hasher = PasswordHasher()


class TokenVerificationError(ValueError):
    """Raised when a JWT bearer token is missing, expired, malformed, or invalid."""


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    *,
    user_id: uuid.UUID,
    settings: Settings,
    is_eval: bool = False,
    expires_minutes: int | None = None,
) -> str:
    """Create a signed JWT bearer token bound to the given user ID."""
    now = datetime.now(UTC)
    ttl_minutes = (
        expires_minutes
        if expires_minutes is not None
        else (
            settings.eval_token_expire_minutes
            if is_eval
            else settings.access_token_expire_minutes
        )
    )
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "is_eval": is_eval,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl_minutes)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str, settings: Settings) -> dict[str, Any]:
    """Decode and validate a signed JWT bearer token."""
    if not token or not token.strip():
        raise TokenVerificationError("Empty bearer token")
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "iat"]},
        )
    except InvalidTokenError as exc:
        raise TokenVerificationError("Invalid or expired bearer token") from exc

    sub = payload.get("sub")
    if not isinstance(sub, str):
        raise TokenVerificationError("Invalid token subject claim")
    try:
        uuid.UUID(sub)
    except ValueError as exc:
        raise TokenVerificationError("Malformed token subject identifier") from exc

    return payload
