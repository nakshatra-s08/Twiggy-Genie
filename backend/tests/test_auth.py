"""Authentication endpoint tests (/api/auth/* and /health)."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _signup_payload(email: str = "alice@example.com") -> dict[str, object]:
    return {
        "email": email,
        "password": "StrongPassword!123",
        "full_name": "Alice Sharma",
        "city": "Bengaluru",
        "address": "12 MG Road, Bengaluru",
        "latitude": 12.9756,
        "longitude": 77.6066,
        "diet": "veg",
        "allergens": ["Peanut", "dairy", "peanut"],
        "default_budget": 450,
    }


def test_health_endpoint(client: TestClient) -> None:
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"


def test_signup_success_and_no_password_leak(client: TestClient, clean_db) -> None:
    resp = client.post("/api/auth/signup", json=_signup_payload("Alice@Example.com"))
    assert resp.status_code == 201, resp.text
    body = resp.json()

    assert body["token_type"] == "bearer"
    assert body["access_token"]
    assert body["user"]["email"] == "alice@example.com"
    assert "password_hash" not in body["user"]
    assert "password" not in body["user"]
    assert body["profile"]["diet"] == "veg"
    assert body["profile"]["allergens"] == ["peanut", "dairy"]
    assert body["profile"]["city"] == "Bengaluru"


def test_duplicate_signup_rejected(client: TestClient, clean_db) -> None:
    first = client.post("/api/auth/signup", json=_signup_payload("dup@example.com"))
    assert first.status_code == 201

    second = client.post("/api/auth/signup", json=_signup_payload("DUP@example.com"))
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "CONFLICT"


def test_login_success_and_invalid_password(client: TestClient, clean_db) -> None:
    client.post("/api/auth/signup", json=_signup_payload("bob@example.com"))

    ok = client.post(
        "/api/auth/login",
        json={"email": "bob@example.com", "password": "StrongPassword!123"},
    )
    assert ok.status_code == 200
    assert ok.json()["access_token"]
    assert "password_hash" not in ok.json()["user"]

    bad_pw = client.post(
        "/api/auth/login",
        json={"email": "bob@example.com", "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401
    assert bad_pw.json()["error"]["code"] == "UNAUTHORIZED"

    unknown = client.post(
        "/api/auth/login",
        json={"email": "nobody@example.com", "password": "StrongPassword!123"},
    )
    assert unknown.status_code == 401


def test_protected_endpoint_rejects_unauthenticated_and_invalid_token(
    client: TestClient, clean_db
) -> None:
    no_auth = client.get("/api/auth/me")
    assert no_auth.status_code == 401

    bad_scheme = client.get("/api/auth/me", headers={"Authorization": "Basic abc"})
    assert bad_scheme.status_code == 401

    bad_jwt = client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert bad_jwt.status_code == 401


def test_me_returns_authenticated_user_and_profile(client: TestClient, clean_db) -> None:
    signup = client.post("/api/auth/signup", json=_signup_payload("carol@example.com"))
    token = signup.json()["access_token"]

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    data = me.json()
    assert data["user"]["email"] == "carol@example.com"
    assert data["profile"]["user_id"] == data["user"]["id"]
    assert "password_hash" not in data["user"]


def test_signup_validation_rejects_invalid_inputs(client: TestClient, clean_db) -> None:
    bad_email = client.post("/api/auth/signup", json=_signup_payload("not-an-email"))
    assert bad_email.status_code == 422

    blank_name_payload = _signup_payload("blank@example.com")
    blank_name_payload["full_name"] = "   "
    assert client.post("/api/auth/signup", json=blank_name_payload).status_code == 422

    short_pw = _signup_payload("short@example.com")
    short_pw["password"] = "short"
    assert client.post("/api/auth/signup", json=short_pw).status_code == 422

    long_pw = _signup_payload("long@example.com")
    long_pw["password"] = "a" * 129
    assert client.post("/api/auth/signup", json=long_pw).status_code == 422

    bad_budget = _signup_payload("budget@example.com")
    bad_budget["default_budget"] = -10
    assert client.post("/api/auth/signup", json=bad_budget).status_code == 422

    zero_budget = _signup_payload("zero@example.com")
    zero_budget["default_budget"] = 0
    assert client.post("/api/auth/signup", json=zero_budget).status_code == 422


def test_signup_trims_fields_and_accepts_optional_address_null(client: TestClient, clean_db) -> None:
    payload = _signup_payload("  Trimmed@Example.com ")
    payload["full_name"] = "  Aarav Mehta  "
    payload["address"] = "   "
    payload["default_budget"] = None
    payload["latitude"] = None
    payload["longitude"] = None
    resp = client.post("/api/auth/signup", json=payload)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["user"]["email"] == "trimmed@example.com"
    assert body["user"]["full_name"] == "Aarav Mehta"
    assert body["profile"]["address"] is None
    assert body["profile"]["default_budget"] is None
