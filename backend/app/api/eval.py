"""Protected evaluation-token provisioning route (/api/eval/token)."""

from __future__ import annotations

import hmac
import threading

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.auth.rate_limit import check_db_rate_limit, get_client_ip
from app.auth.schemas import EvalTokenRequest, EvalTokenResponse
from app.auth.service import create_eval_user_token
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User, utc_now

router = APIRouter(prefix="/api/eval", tags=["Evaluation"])

# Stable 64-bit PostgreSQL advisory lock ID serializing eval quota check+insert atomically.
_EVAL_QUOTA_ADVISORY_LOCK_ID = 8247519036421985
_sqlite_eval_lock = threading.Lock()


@router.post(
    "/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Provision a fresh expiring evaluation user and return a bearer token",
)
def generate_eval_token(
    payload: EvalTokenRequest,
    request: Request,
    x_eval_key: str | None = Header(default=None, alias="X-Eval-Key"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EvalTokenResponse:
    if not settings.eval_token_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Evaluation token provisioning is disabled on this environment.",
        )

    expected_key = (settings.eval_api_key or "").strip()
    if not expected_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Evaluation API key is not configured.",
        )
    if not x_eval_key or not hmac.compare_digest(x_eval_key.strip(), expected_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid X-Eval-Key credential.",
        )

    client_ip = get_client_ip(request, settings)
    allowed, retry_after = check_db_rate_limit(
        db,
        bucket="eval_token",
        client_key=client_ip,
        max_requests=settings.eval_rate_limit_per_minute,
        window_seconds=60.0,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Evaluation token rate limit exceeded. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    # Atomic quota enforcement (PostgreSQL advisory transaction lock; process mutex on SQLite).
    is_pg = db.get_bind().dialect.name == "postgresql"
    if is_pg:
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"),
            {"lock_id": _EVAL_QUOTA_ADVISORY_LOCK_ID},
        )
        now = utc_now()
        active_eval_count = int(
            db.scalar(
                select(func.count(User.id)).where(
                    User.is_eval.is_(True),
                    User.is_active.is_(True),
                    User.eval_expires_at.is_not(None),
                    User.eval_expires_at > now,
                )
            )
            or 0
        )
        if active_eval_count >= settings.eval_max_accounts:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Evaluation account quota reached. Run cleanup before provisioning more accounts.",
            )
        # create_eval_user_token commits inside the same transaction, releasing the advisory lock.
        token, _user = create_eval_user_token(db, payload, settings)
        return EvalTokenResponse(token=token)

    with _sqlite_eval_lock:
        now = utc_now()
        active_eval_count = int(
            db.scalar(
                select(func.count(User.id)).where(
                    User.is_eval.is_(True),
                    User.is_active.is_(True),
                    User.eval_expires_at.is_not(None),
                    User.eval_expires_at > now,
                )
            )
            or 0
        )
        if active_eval_count >= settings.eval_max_accounts:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Evaluation account quota reached. Run cleanup before provisioning more accounts.",
            )
        token, _user = create_eval_user_token(db, payload, settings)
        return EvalTokenResponse(token=token)
