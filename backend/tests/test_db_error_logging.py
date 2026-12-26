"""Regression tests for safe server-side SQLAlchemy exception logging."""

from __future__ import annotations

import logging

from fastapi import APIRouter
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError

from app.main import create_app


class _FakePgError(Exception):
    """Mimics a psycopg error containing a sensitive URL/token that must be redacted."""


def test_sqlalchemy_exception_handler_logs_sanitized_error_and_hides_details(caplog) -> None:
    app = create_app()
    test_router = APIRouter()

    @test_router.get("/__test_db_err")
    def _boom():
        orig = _FakePgError(
            'relation "rate_limit_events" does not exist '
            "postgresql://admin:SuperSecretPass@db.example.com/neondb token=jwt_secret_123"
        )
        raise ProgrammingError(
            "SELECT * FROM users WHERE password_hash = %(pw)s",
            {"pw": "argon2_secret_value_NEVER_LOG"},
            orig,
        )

    app.include_router(test_router)

    with caplog.at_level(logging.ERROR, logger="twiggy.db"):
        with TestClient(app, raise_server_exceptions=False) as client:
            resp = client.get("/__test_db_err")

    assert resp.status_code == 500
    assert resp.json() == {
        "error": {
            "code": "DATABASE_ERROR",
            "message": "An internal database error occurred",
            "details": None,
        }
    }

    assert len(caplog.records) == 1
    msg = caplog.records[0].getMessage()
    # Diagnostic signal IS logged:
    assert "ProgrammingError" in msg
    assert "_FakePgError" in msg
    assert "rate_limit_events" in msg
    assert "/__test_db_err" in msg
    assert "Traceback" in msg or 'File "' in msg
    # Sensitive values are NEVER logged:
    assert "argon2_secret_value_NEVER_LOG" not in msg
    assert "SuperSecretPass" not in msg
    assert "jwt_secret_123" not in msg
    assert "password_hash" not in msg
