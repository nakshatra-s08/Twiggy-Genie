"""Evaluation-token endpoint tests (POST /api/eval/token)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
def test_eval_token_accepts_all_four_diets(
    client: TestClient, clean_db, diet: str
) -> None:
    resp = client.post(
        "/api/eval/token",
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
    payload = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
    r1 = client.post("/api/eval/token", json=payload)
    r2 = client.post("/api/eval/token", json=payload)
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
    bad_diet = client.post(
        "/api/eval/token",
        json={"diet": "keto", "allergens": [], "city": "Delhi", "budget": 300},
    )
    assert bad_diet.status_code == 422

    missing_city = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": []},
    )
    assert missing_city.status_code == 422

    missing_diet = client.post(
        "/api/eval/token",
        json={"allergens": ["dairy"], "city": "Pune"},
    )
    assert missing_diet.status_code == 422

    bad_budget = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Pune", "budget": -100},
    )
    assert bad_budget.status_code == 422
