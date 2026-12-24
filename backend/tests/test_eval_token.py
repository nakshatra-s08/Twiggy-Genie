"""Evaluation-token endpoint security, lifecycle, cleanup, and auth rate-limit tests."""

from __future__ import annotations

import os
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.rate_limit import reset_all_rate_limiters
from app.auth.service import cleanup_expired_eval_accounts
from app.config import get_settings
from app.database.models import User, utc_now


def _eval_headers() -> dict[str, str]:
    return {"X-Eval-Key": os.environ["EVAL_API_KEY"]}


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_token_accepts_all_four_diets(
    client: TestClient, clean_db, diet: str
) -> None:
    reset_all_rate_limiters(clean_db)
    resp = client.post(
        "/api/eval/token",
        headers=_eval_headers(),
        json={
            "diet": diet,
            "allergens": ["Peanut", "shellfish"],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert list(body.keys()) == ["token"]
    token = body["token"]
    assert isinstance(token, str) and len(token) > 20

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200, me.text
    profile = me.json()["profile"]
    assert profile["diet"] == diet
    assert profile["allergens"] == ["peanut", "shellfish"]
    assert profile["city"] == "Bengaluru"
    assert float(profile["default_budget"]) == 500.0


def test_eval_token_creates_distinct_users(client: TestClient, clean_db) -> None:
    reset_all_rate_limiters(clean_db)
    payload = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    r1 = client.post("/api/eval/token", headers=_eval_headers(), json=payload)
    r2 = client.post("/api/eval/token", headers=_eval_headers(), json=payload)
    assert r1.status_code == 200 and r2.status_code == 200

    t1, t2 = r1.json()["token"], r2.json()["token"]
    assert t1 != t2

    u1 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {t1}"}).json()["user"]
    u2 = client.get("/api/auth/me", headers={"Authorization": f"Bearer {t2}"}).json()["user"]
    assert u1["id"] != u2["id"]
    assert u1["email"] != u2["email"]


def test_eval_token_rejects_invalid_diet_and_missing_fields(
    client: TestClient, clean_db
) -> None:
    reset_all_rate_limiters(clean_db)
    bad_diet = client.post(
        "/api/eval/token",
        headers=_eval_headers(),
        json={"diet": "keto", "allergens": [], "city": "Delhi", "budget": 300},
    )
    assert bad_diet.status_code == 422

    missing_city = client.post(
        "/api/eval/token",
        headers=_eval_headers(),
        json={"diet": "veg", "allergens": []},
    )
    assert missing_city.status_code == 422

    missing_diet = client.post(
        "/api/eval/token",
        headers=_eval_headers(),
        json={"allergens": ["dairy"], "city": "Pune"},
    )
    assert missing_diet.status_code == 422

    bad_budget = client.post(
        "/api/eval/token",
        headers=_eval_headers(),
        json={"diet": "veg", "allergens": [], "city": "Pune", "budget": -100},
    )
    assert bad_budget.status_code == 422


def test_eval_token_disabled_and_requires_valid_key(
    client: TestClient, clean_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_all_rate_limiters(clean_db)
    payload = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 400}

    # Missing or invalid X-Eval-Key -> 401
    assert client.post("/api/eval/token", json=payload).status_code == 401
    assert (
        client.post("/api/eval/token", headers={"X-Eval-Key": "wrong-key"}, json=payload).status_code
        == 401
    )

    # Disabled environment -> 403
    monkeypatch.setenv("EVAL_TOKEN_ENABLED", "false")
    get_settings.cache_clear()
    try:
        resp = client.post("/api/eval/token", headers=_eval_headers(), json=payload)
        assert resp.status_code == 403
    finally:
        monkeypatch.setenv("EVAL_TOKEN_ENABLED", "true")
        get_settings.cache_clear()


def test_eval_token_rate_limit_and_quota(
    client: TestClient, clean_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_all_rate_limiters(clean_db)
    payload = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 400}

    monkeypatch.setenv("EVAL_RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("EVAL_MAX_ACCOUNTS", "10")
    get_settings.cache_clear()
    try:
        assert client.post("/api/eval/token", headers=_eval_headers(), json=payload).status_code == 200
        assert client.post("/api/eval/token", headers=_eval_headers(), json=payload).status_code == 200
        limited = client.post("/api/eval/token", headers=_eval_headers(), json=payload)
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers
    finally:
        monkeypatch.setenv("EVAL_RATE_LIMIT_PER_MINUTE", "200")
        get_settings.cache_clear()

    reset_all_rate_limiters(clean_db)
    monkeypatch.setenv("EVAL_MAX_ACCOUNTS", "2")
    get_settings.cache_clear()
    try:
        quota_hit = client.post("/api/eval/token", headers=_eval_headers(), json=payload)
        assert quota_hit.status_code == 429
    finally:
        monkeypatch.setenv("EVAL_MAX_ACCOUNTS", "500")
        get_settings.cache_clear()


def test_eval_account_expiry_and_cleanup(
    client: TestClient, clean_db: Session
) -> None:
    reset_all_rate_limiters(clean_db)
    resp = client.post(
        "/api/eval/token",
        headers=_eval_headers(),
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    )
    assert resp.status_code == 200
    token = resp.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    user_id = uuid.UUID(me.json()["user"]["id"])

    user = clean_db.get(User, user_id)
    assert user is not None and user.is_eval and user.eval_expires_at is not None
    user.eval_expires_at = utc_now() - timedelta(minutes=5)
    clean_db.commit()

    # Expired eval account is rejected immediately by get_current_user.
    expired_resp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert expired_resp.status_code == 401

    # Cleanup removes expired eval users without orders/payments.
    stats = cleanup_expired_eval_accounts(clean_db)
    assert stats["deleted"] == 1
    assert stats["deactivated"] == 0
    assert clean_db.scalar(select(User.id).where(User.id == user_id)) is None


def test_auth_signup_and_login_rate_limits(
    client: TestClient, clean_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_all_rate_limiters(clean_db)
    monkeypatch.setenv("AUTH_RATE_LIMIT_ENABLED", "true")
    monkeypatch.setenv("SIGNUP_RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("LOGIN_RATE_LIMIT_PER_MINUTE", "2")
    get_settings.cache_clear()
    try:
        for idx in range(2):
            r = client.post(
                "/api/auth/signup",
                json={
                    "email": f"rl-user-{idx}@example.com",
                    "password": "StrongPassword!123",
                    "full_name": f"RL User {idx}",
                    "diet": "veg",
                    "city": "Bengaluru",
                },
            )
            assert r.status_code == 201
        r_blocked = client.post(
            "/api/auth/signup",
            json={
                "email": "rl-user-2@example.com",
                "password": "StrongPassword!123",
                "full_name": "RL User 2",
                "diet": "veg",
                "city": "Bengaluru",
            },
        )
        assert r_blocked.status_code == 429

        # Login rate limit does not leak account existence.
        l1 = client.post(
            "/api/auth/login",
            json={"email": "missing@example.com", "password": "WrongPassword!1"},
        )
        l2 = client.post(
            "/api/auth/login",
            json={"email": "rl-user-0@example.com", "password": "WrongPassword!1"},
        )
        assert l1.status_code == 401 and l2.status_code == 401
        assert l1.json()["error"]["message"] == l2.json()["error"]["message"]
        l3 = client.post(
            "/api/auth/login",
            json={"email": "rl-user-0@example.com", "password": "WrongPassword!1"},
        )
        assert l3.status_code == 429
    finally:
        monkeypatch.setenv("AUTH_RATE_LIMIT_ENABLED", "false")
        get_settings.cache_clear()
        reset_all_rate_limiters(clean_db)
