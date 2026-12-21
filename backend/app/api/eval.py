"""Evaluation-token provisioning route (/api/eval/token)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.auth.schemas import EvalTokenRequest, EvalTokenResponse
from app.auth.service import create_eval_user_token
from app.config import Settings, get_settings
from app.database.connection import get_db

router = APIRouter(prefix="/api/eval", tags=["Evaluation"])


@router.post(
    "/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Provision a fresh evaluation user and return a bearer token",
)
def generate_eval_token(
    payload: EvalTokenRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> EvalTokenResponse:
    token, _user = create_eval_user_token(db, payload, settings)
    return EvalTokenResponse(token=token)
