"""Profile retrieval, validation, and user-isolation tests."""

from __future__ import annotations

from fastapi.testclient import TestClient


def _create_user_token(client: TestClient, email: str, diet: str = "veg") -> tuple[str, str]:
    resp = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": "StrongPassword!123",
            "full_name": email.split("@")[0].title(),
            "city": "Mumbai",
            "diet": diet,
            "allergens": ["soy"],
            "default_budget": 350,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["user"]["id"]


def test_profile_retrieval_and_update(client: TestClient, clean_db) -> None:
    token, user_id = _create_user_token(client, "user1@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    get_resp = client.get("/api/profile", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["user_id"] == user_id
    assert get_resp.json()["diet"] == "veg"

    update_resp = client.put(
        "/api/profile",
        headers=headers,
        json={
            "full_name": "Updated Name",
            "city": "Pune",
            "address": "42 FC Road, Pune",
            "latitude": 18.5204,
            "longitude": 73.8567,
            "diet": "jain",
            "allergens": ["Gluten", "dairy"],
            "default_budget": 600,
        },
    )
    assert update_resp.status_code == 200, update_resp.text
    updated = update_resp.json()
    assert updated["full_name"] == "Updated Name"
    assert updated["city"] == "Pune"
    assert updated["address"] == "42 FC Road, Pune"
    assert updated["latitude"] == 18.5204
    assert updated["longitude"] == 73.8567
    assert updated["diet"] == "jain"
    assert updated["allergens"] == ["gluten", "dairy"]
    assert float(updated["default_budget"]) == 600.0


def test_profile_invalid_diet_and_partial_coords_rejected(
    client: TestClient, clean_db
) -> None:
    token, _ = _create_user_token(client, "user2@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    bad_diet = client.put("/api/profile", headers=headers, json={"diet": "vegan"})
    assert bad_diet.status_code == 422

    one_coord = client.put("/api/profile", headers=headers, json={"latitude": 19.07})
    assert one_coord.status_code == 422


def test_user_cannot_modify_or_read_another_users_profile(
    client: TestClient, clean_db
) -> None:
    token_a, user_a_id = _create_user_token(client, "a@example.com", diet="veg")
    token_b, user_b_id = _create_user_token(client, "b@example.com", diet="nonveg")

    # Attempting to sneak another user's ID into PUT /api/profile is rejected.
    spoof = client.put(
        "/api/profile",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"user_id": user_b_id, "diet": "jain"},
    )
    assert spoof.status_code == 422

    # User A's reads/updates only touch User A.
    a_profile = client.get("/api/profile", headers={"Authorization": f"Bearer {token_a}"})
    assert a_profile.json()["user_id"] == user_a_id
    assert a_profile.json()["diet"] == "veg"

    b_profile = client.get("/api/profile", headers={"Authorization": f"Bearer {token_b}"})
    assert b_profile.json()["user_id"] == user_b_id
    assert b_profile.json()["diet"] == "nonveg"

    # Unauthenticated profile access is rejected.
    assert client.get("/api/profile").status_code == 401
    assert client.put("/api/profile", json={"city": "Delhi"}).status_code == 401
