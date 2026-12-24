"""Phase 7 restaurant operations, delivery assignment, lifecycle, and concurrency tests."""

from __future__ import annotations

import concurrent.futures
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.database.models import Dish, Order, Restaurant
from app.delivery.models import Delivery, DeliveryPartner
from app.delivery.service import mark_order_ready_and_assign
from app.payments.models import Payment
from scripts.seed_operations import seed_operations


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, email: str, password: str) -> str:
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _make_customer_token(client: TestClient, *, city: str = "Bengaluru") -> str:
    import os

    resp = client.post(
        "/api/eval/token",
        headers={"X-Eval-Key": os.environ["EVAL_API_KEY"]},
        json={"diet": "veg", "allergens": [], "city": city, "budget": 600},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _place_order(client: TestClient, token: str, dish_id: str) -> dict:
    assert (
        client.post("/api/cart/items", headers=_auth(token), json={"dish_id": dish_id}).status_code
        == 201
    )
    p = client.post("/api/orders/preview", headers=_auth(token))
    assert p.status_code == 200, p.text
    placed = client.post(
        "/api/orders",
        headers=_auth(token),
        json={"confirmation_id": p.json()["confirmation_id"]},
    )
    assert placed.status_code == 201, placed.text
    return placed.json()


def _mark_paid(session: Session, order_id: str) -> None:
    row = session.get(Order, uuid.UUID(order_id))
    assert row is not None
    session.add(
        Payment(
            order_id=row.id,
            user_id=row.user_id,
            gateway="razorpay",
            gateway_order_id=f"order_ops_{row.id.hex[:12]}",
            gateway_payment_id=f"pay_ops_{row.id.hex[:12]}",
            amount=row.total,
            currency="INR",
            status="CAPTURED",
            signature_verified=True,
        )
    )
    session.commit()


def _first_veg_dish(session: Session, restaurant_id: str) -> Dish:
    dish = session.scalar(
        select(Dish).where(Dish.restaurant_id == restaurant_id, Dish.veg_type == "veg")
    )
    assert dish is not None
    return dish


@pytest.fixture()
def ops_env(client: TestClient, user_clean_db: Session) -> dict[str, str]:
    import secrets

    pw_r1 = secrets.token_urlsafe(16)
    pw_r2 = secrets.token_urlsafe(16)
    pw_del = secrets.token_urlsafe(16)
    seed_operations(
        user_clean_db,
        reset_partner_status=True,
        app_env="test",
        password_overrides={
            "DEMO_OPERATOR_R001_PASSWORD": pw_r1,
            "DEMO_OPERATOR_R002_PASSWORD": pw_r2,
            "DEMO_DELIVERY_OPERATOR_PASSWORD": pw_del,
        },
    )
    # Ensure R001 and R002 are open for tests without modifying dataset files.
    for rid in ("R001", "R002"):
        r = user_clean_db.get(Restaurant, rid)
        if r is not None and not r.is_open:
            r.is_open = True
    user_clean_db.commit()
    return {
        "op_r001": _login(client, "operator.r001@twiggy-demo.example.com", pw_r1),
        "op_r002": _login(client, "operator.r002@twiggy-demo.example.com", pw_r2),
        "delivery_ops": _login(client, "delivery.ops@twiggy-demo.example.com", pw_del),
        "cust_a": _make_customer_token(client, city="Bengaluru"),
        "cust_b": _make_customer_token(client, city="Bengaluru"),
    }


def test_restaurant_operator_isolation_and_payment_gate(
    client: TestClient, user_clean_db: Session, ops_env: dict[str, str]
) -> None:
    d_r1 = _first_veg_dish(user_clean_db, "R001")
    d_r2 = _first_veg_dish(user_clean_db, "R002")

    o1 = _place_order(client, ops_env["cust_a"], d_r1.id)
    o2 = _place_order(client, ops_env["cust_b"], d_r2.id)

    # Customers cannot access operator or delivery dashboards.
    assert client.get("/api/restaurant/orders", headers=_auth(ops_env["cust_a"])).status_code == 403
    assert client.get("/api/deliveries", headers=_auth(ops_env["cust_a"])).status_code == 403

    # Operator R001 sees ONLY R001's order.
    r1_list = client.get("/api/restaurant/orders", headers=_auth(ops_env["op_r001"])).json()["orders"]
    assert [o["order_id"] for o in r1_list] == [o1["order_id"]]
    assert client.get(f"/api/restaurant/orders/{o2['order_id']}", headers=_auth(ops_env["op_r001"])).status_code == 404

    # Operator R002 cannot accept, reject, prepare, or ready R001's order.
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r002"])).status_code == 404
    assert client.post(
        f"/api/restaurant/orders/{o1['order_id']}/reject",
        headers=_auth(ops_env["op_r002"]),
        json={"reason": "Wrong operator"},
    ).status_code == 404

    # Unpaid order CANNOT be accepted even by the rightful operator.
    unpaid_accept = client.post(
        f"/api/restaurant/orders/{o1['order_id']}/accept",
        headers=_auth(ops_env["op_r001"]),
    )
    assert unpaid_accept.status_code == 409
    assert unpaid_accept.json()["error"]["code"] == "PAYMENT_REQUIRED"

    # Cannot jump PLACED -> PREPARING or PLACED -> READY_FOR_PICKUP.
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/prepare", headers=_auth(ops_env["op_r001"])).status_code == 409
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/ready", headers=_auth(ops_env["op_r001"])).status_code == 409

    # Paid order CAN be accepted (idempotent on repeat).
    _mark_paid(user_clean_db, o1["order_id"])
    acc = client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r001"]))
    assert acc.status_code == 200
    assert acc.json()["status"] == "ACCEPTED"
    acc_dup = client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r001"]))
    assert acc_dup.status_code == 200
    assert acc_dup.json()["status"] == "ACCEPTED"


def test_reject_order_and_block_further_progression(
    client: TestClient, user_clean_db: Session, ops_env: dict[str, str]
) -> None:
    d_r1 = _first_veg_dish(user_clean_db, "R001")
    o1 = _place_order(client, ops_env["cust_a"], d_r1.id)

    rej = client.post(
        f"/api/restaurant/orders/{o1['order_id']}/reject",
        headers=_auth(ops_env["op_r001"]),
        json={"reason": "Kitchen closing early"},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "REJECTED"
    assert rej.json()["rejection_reason"] == "Kitchen closing early"

    # Rejected order appears in category=rejected and cannot proceed to prepare/ready/accept.
    rej_list = client.get(
        "/api/restaurant/orders?category=rejected", headers=_auth(ops_env["op_r001"])
    ).json()["orders"]
    assert any(o["order_id"] == o1["order_id"] for o in rej_list)
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/prepare", headers=_auth(ops_env["op_r001"])).status_code == 409
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/ready", headers=_auth(ops_env["op_r001"])).status_code == 409
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r001"])).status_code == 409


def test_nearest_partner_assignment_and_full_delivery_lifecycle(
    client: TestClient, user_clean_db: Session, ops_env: dict[str, str]
) -> None:
    r1 = user_clean_db.get(Restaurant, "R001")
    assert r1 is not None
    # Place DP002 right at R001, DP001 slightly farther, so DP002 MUST be selected!
    dp1 = user_clean_db.get(DeliveryPartner, "DP001")
    dp2 = user_clean_db.get(DeliveryPartner, "DP002")
    assert dp1 is not None and dp2 is not None
    dp1.status = "AVAILABLE"
    dp1.current_latitude = r1.latitude + 0.08
    dp1.current_longitude = r1.longitude + 0.08
    dp2.status = "AVAILABLE"
    dp2.current_latitude = r1.latitude + 0.001
    dp2.current_longitude = r1.longitude + 0.001
    user_clean_db.commit()

    d_r1 = _first_veg_dish(user_clean_db, "R001")
    o1 = _place_order(client, ops_env["cust_a"], d_r1.id)
    _mark_paid(user_clean_db, o1["order_id"])

    client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{o1['order_id']}/prepare", headers=_auth(ops_env["op_r001"]))
    ready = client.post(f"/api/restaurant/orders/{o1['order_id']}/ready", headers=_auth(ops_env["op_r001"]))
    assert ready.status_code == 200, ready.text
    ready_data = ready.json()
    assert ready_data["assignment_pending"] is False
    assert ready_data["delivery"]["delivery_partner_id"] == "DP002"
    assert ready_data["delivery"]["status"] == "ASSIGNED"
    delivery_id = ready_data["delivery"]["id"]

    # Invalid skips: start before pickup, complete before start.
    assert client.post(f"/api/deliveries/{delivery_id}/start", headers=_auth(ops_env["delivery_ops"])).status_code == 409
    assert client.post(f"/api/deliveries/{delivery_id}/complete", headers=_auth(ops_env["delivery_ops"])).status_code == 409

    # Pickup -> Start transit -> Complete (each step idempotent).
    p = client.post(f"/api/deliveries/{delivery_id}/pickup", headers=_auth(ops_env["delivery_ops"]))
    assert p.status_code == 200 and p.json()["status"] == "PICKED_UP"
    assert client.post(f"/api/deliveries/{delivery_id}/pickup", headers=_auth(ops_env["delivery_ops"])).status_code == 200

    s = client.post(f"/api/deliveries/{delivery_id}/start", headers=_auth(ops_env["delivery_ops"]))
    assert s.status_code == 200 and s.json()["status"] == "IN_TRANSIT"
    assert client.get(f"/api/orders/{o1['order_id']}", headers=_auth(ops_env["cust_a"])).json()["status"] == "OUT_FOR_DELIVERY"

    # Tracking authorization: owning customer OK, operator R001 OK, cust_b & op_r002 BLOCKED!
    trk = client.get(f"/api/deliveries/{delivery_id}/tracking", headers=_auth(ops_env["cust_a"]))
    assert trk.status_code == 200
    assert trk.json()["is_demo"] is True
    assert trk.json()["partner_name"] == "Diya Nair (Demo)"
    assert client.get(f"/api/deliveries/{delivery_id}/tracking", headers=_auth(ops_env["op_r001"])).status_code == 200
    assert client.get(f"/api/deliveries/{delivery_id}/tracking", headers=_auth(ops_env["cust_b"])).status_code == 404
    assert client.get(f"/api/deliveries/{delivery_id}/tracking", headers=_auth(ops_env["op_r002"])).status_code == 404

    # Complete delivery marks Order DELIVERED and restores DP002 to AVAILABLE.
    comp = client.post(f"/api/deliveries/{delivery_id}/complete", headers=_auth(ops_env["delivery_ops"]))
    assert comp.status_code == 200 and comp.json()["status"] == "DELIVERED"
    assert client.get(f"/api/orders/{o1['order_id']}", headers=_auth(ops_env["cust_a"])).json()["status"] == "DELIVERED"
    user_clean_db.expire_all()
    assert user_clean_db.get(DeliveryPartner, "DP002").status == "AVAILABLE"  # type: ignore[union-attr]


def test_no_available_partner_pending_and_manual_assign(
    client: TestClient, user_clean_db: Session, ops_env: dict[str, str]
) -> None:
    # Set all Bengaluru partners OFFLINE; unavailable partners must be ignored.
    for pid in ("DP001", "DP002"):
        p = user_clean_db.get(DeliveryPartner, pid)
        assert p is not None
        p.status = "OFFLINE"
    user_clean_db.commit()

    d_r1 = _first_veg_dish(user_clean_db, "R001")
    o1 = _place_order(client, ops_env["cust_a"], d_r1.id)
    _mark_paid(user_clean_db, o1["order_id"])
    client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{o1['order_id']}/prepare", headers=_auth(ops_env["op_r001"]))

    ready = client.post(f"/api/restaurant/orders/{o1['order_id']}/ready", headers=_auth(ops_env["op_r001"]))
    assert ready.status_code == 200
    assert ready.json()["assignment_pending"] is True
    assert ready.json()["delivery"]["status"] == "PENDING_ASSIGNMENT"
    assert ready.json()["delivery"]["delivery_partner_id"] is None
    delivery_id = ready.json()["delivery"]["id"]

    # Pickup before assignment must fail.
    assert client.post(f"/api/deliveries/{delivery_id}/pickup", headers=_auth(ops_env["delivery_ops"])).status_code == 409

    # Manual assign by unauthorized customer rejected.
    assert client.post(
        f"/api/deliveries/{delivery_id}/assign",
        headers=_auth(ops_env["cust_a"]),
        json={"partner_id": "DP001"},
    ).status_code == 403

    # Manual assign to OFFLINE partner rejected.
    assert client.post(
        f"/api/deliveries/{delivery_id}/assign",
        headers=_auth(ops_env["delivery_ops"]),
        json={"partner_id": "DP001"},
    ).status_code == 409

    # Bring DP001 back AVAILABLE -> manual assign succeeds.
    dp1 = user_clean_db.get(DeliveryPartner, "DP001")
    assert dp1 is not None
    dp1.status = "AVAILABLE"
    user_clean_db.commit()

    assigned = client.post(
        f"/api/deliveries/{delivery_id}/assign",
        headers=_auth(ops_env["delivery_ops"]),
        json={"partner_id": "DP001"},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["status"] == "ASSIGNED"
    assert assigned.json()["delivery_partner_id"] == "DP001"


def test_concurrent_ready_orders_cannot_double_book_single_partner(
    client: TestClient, seeded_engine, user_clean_db: Session, ops_env: dict[str, str]
) -> None:
    # Only ONE partner (DP001) available in Bengaluru.
    dp1 = user_clean_db.get(DeliveryPartner, "DP001")
    dp2 = user_clean_db.get(DeliveryPartner, "DP002")
    assert dp1 is not None and dp2 is not None
    dp1.status = "AVAILABLE"
    dp2.status = "OFFLINE"
    user_clean_db.commit()

    d_r1 = _first_veg_dish(user_clean_db, "R001")
    o1 = _place_order(client, ops_env["cust_a"], d_r1.id)
    o2 = _place_order(client, ops_env["cust_b"], d_r1.id)
    _mark_paid(user_clean_db, o1["order_id"])
    _mark_paid(user_clean_db, o2["order_id"])
    client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{o1['order_id']}/prepare", headers=_auth(ops_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{o2['order_id']}/accept", headers=_auth(ops_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{o2['order_id']}/prepare", headers=_auth(ops_env["op_r001"]))

    SessionMaker = sessionmaker(bind=seeded_engine, autoflush=False, autocommit=False, expire_on_commit=False)
    settings = get_settings()

    def _ready(rid: str, oid: str) -> str:
        with SessionMaker() as session:
            res = mark_order_ready_and_assign(session, rid, uuid.UUID(oid), settings)
            return res.delivery.status

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_ready, "R001", o1["order_id"])
        f2 = pool.submit(_ready, "R001", o2["order_id"])
        outcomes = sorted([f1.result(), f2.result()])

    assert outcomes == ["ASSIGNED", "PENDING_ASSIGNMENT"], f"Unexpected outcomes: {outcomes}"
    user_clean_db.expire_all()
    active_dp1 = user_clean_db.scalars(
        select(Delivery).where(
            Delivery.delivery_partner_id == "DP001",
            Delivery.status.in_(("ASSIGNED", "PICKED_UP", "IN_TRANSIT")),
        )
    ).all()
    assert len(active_dp1) == 1


def test_cancelled_order_blocked_and_signup_cannot_escalate_role(
    client: TestClient, user_clean_db: Session, ops_env: dict[str, str]
) -> None:
    # Public signup rejects privilege escalation fields (extra="forbid").
    esc = client.post(
        "/api/auth/signup",
        json={
            "email": "attacker@example.com",
            "password": "StrongPassword!123",
            "full_name": "Attacker",
            "city": "Bengaluru",
            "diet": "veg",
            "role": "delivery_operator",
        },
    )
    assert esc.status_code == 422

    # Cancelled order cannot be assigned or accepted by restaurant.
    d_r1 = _first_veg_dish(user_clean_db, "R001")
    o1 = _place_order(client, ops_env["cust_a"], d_r1.id)
    assert client.post(f"/api/orders/{o1['order_id']}/cancel", headers=_auth(ops_env["cust_a"])).status_code == 200
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/accept", headers=_auth(ops_env["op_r001"])).status_code == 409
    assert client.post(f"/api/restaurant/orders/{o1['order_id']}/ready", headers=_auth(ops_env["op_r001"])).status_code == 409

    # Seeded partner pool has >= 8 deterministic demo partners across all 6 cities.
    partners = client.get("/api/deliveries/partners", headers=_auth(ops_env["delivery_ops"])).json()
    assert len(partners) == 12
    assert {p["city"] for p in partners} == {
        "Bengaluru",
        "Mumbai",
        "Delhi",
        "Hyderabad",
        "Chennai",
        "Pune",
    }
    assert all(p["is_demo"] is True for p in partners)

    # Original 120 restaurants and 3,000 dishes untouched.
    assert user_clean_db.query(Restaurant).count() == 120
    assert user_clean_db.query(Dish).count() == 3000
