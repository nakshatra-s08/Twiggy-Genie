"""Phase 8 customer delivery tracking, simulated movement, dynamic ETA, SSE, and reorder tests."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import Dish, Order, Restaurant
from app.delivery.events import TrackingEventBus, tracking_bus
from app.delivery.models import Delivery, DeliveryPartner
from app.delivery.simulator import (
    compute_dynamic_eta,
    estimate_route_progress,
    next_transit_fraction,
)
from app.payments.models import Payment
from scripts.seed_operations import seed_operations


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(client: TestClient, email: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def _make_customer(client: TestClient, *, diet: str = "veg", city: str = "Bengaluru") -> str:
    import os

    r = client.post(
        "/api/eval/token",
        headers={"X-Eval-Key": os.environ["EVAL_API_KEY"]},
        json={"diet": diet, "allergens": [], "city": city, "budget": 600},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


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
            gateway_order_id=f"order_trk_{row.id.hex[:12]}",
            gateway_payment_id=f"pay_trk_{row.id.hex[:12]}",
            amount=row.total,
            currency="INR",
            status="CAPTURED",
            signature_verified=True,
        )
    )
    session.commit()


def _veg_dish(session: Session, rid: str = "R001") -> Dish:
    dish = session.scalar(select(Dish).where(Dish.restaurant_id == rid, Dish.veg_type == "veg"))
    assert dish is not None
    return dish


@pytest.fixture()
def trk_env(client: TestClient, user_clean_db: Session) -> dict[str, str]:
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
    r1 = user_clean_db.get(Restaurant, "R001")
    if r1 is not None and not r1.is_open:
        r1.is_open = True
    user_clean_db.commit()
    return {
        "op_r001": _login(client, "operator.r001@twiggy-demo.example.com", pw_r1),
        "op_r002": _login(client, "operator.r002@twiggy-demo.example.com", pw_r2),
        "delivery_ops": _login(client, "delivery.ops@twiggy-demo.example.com", pw_del),
        "cust_a": _make_customer(client),
        "cust_b": _make_customer(client),
    }


def test_tracking_ownership_and_eight_stage_progression(
    client: TestClient, user_clean_db: Session, trk_env: dict[str, str]
) -> None:
    dish = _veg_dish(user_clean_db, "R001")
    order = _place_order(client, trk_env["cust_a"], dish.id)
    oid = order["order_id"]

    # Before assignment, tracking works and returns all 8 stages with only PLACED reached.
    s0 = client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["cust_a"]))
    assert s0.status_code == 200, s0.text
    snap0 = s0.json()
    assert len(snap0["timeline"]) == 8
    assert snap0["timeline"][0]["state"] == "current"
    assert snap0["timeline"][1]["state"] == "pending"
    assert snap0["partner_name"] is None
    assert snap0["is_demo"] is True

    # Cross-user and wrong-restaurant tracking/SSE rejected.
    assert client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["cust_b"])).status_code == 404
    assert client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["op_r002"])).status_code == 404
    assert client.get(f"/api/orders/{oid}/events", headers=_auth(trk_env["cust_b"])).status_code == 404
    assert client.get(f"/api/orders/{oid}/events").status_code == 401

    # Owning restaurant operator and delivery operator can view.
    assert client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["op_r001"])).status_code == 200
    assert client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["delivery_ops"])).status_code == 200

    # Progress order to IN_TRANSIT and verify deterministic movement (25% -> 50% -> 75% -> 90% -> 100%).
    _mark_paid(user_clean_db, oid)
    client.post(f"/api/restaurant/orders/{oid}/accept", headers=_auth(trk_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{oid}/prepare", headers=_auth(trk_env["op_r001"]))
    ready = client.post(f"/api/restaurant/orders/{oid}/ready", headers=_auth(trk_env["op_r001"])).json()
    did = ready["delivery"]["id"]

    # Phone number must not leak on customer tracking snapshot.
    snap_assigned = client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["cust_a"])).json()
    assert snap_assigned["partner_name"] is not None
    assert "partner_phone" not in snap_assigned

    # Customer cannot advance location.
    assert client.post(f"/api/deliveries/{did}/advance-location", headers=_auth(trk_env["cust_a"])).status_code == 403
    # Cannot advance before IN_TRANSIT.
    assert client.post(f"/api/deliveries/{did}/advance-location", headers=_auth(trk_env["delivery_ops"])).status_code == 409

    client.post(f"/api/deliveries/{did}/pickup", headers=_auth(trk_env["delivery_ops"]))
    started = client.post(f"/api/deliveries/{did}/start", headers=_auth(trk_env["delivery_ops"])).json()
    assert started["progress_percent"] == 25

    prev_progress = started["progress_percent"]
    expected_steps = [50, 75, 90, 90]
    for exp in expected_steps:
        moved = client.post(
            f"/api/deliveries/{did}/advance-location", headers=_auth(trk_env["delivery_ops"])
        )
        assert moved.status_code == 200, moved.text
        cur_p = moved.json()["progress_percent"]
        assert cur_p >= prev_progress  # strictly monotonic, never backwards
        assert cur_p == exp
        prev_progress = cur_p

        snap = client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["cust_a"])).json()
        assert -90 <= snap["simulated_latitude"] <= 90
        assert -180 <= snap["simulated_longitude"] <= 180
        assert snap["eta_min_minutes"] >= 1
        assert snap["eta_max_minutes"] >= snap["eta_min_minutes"]

    # Complete -> partner placed strictly at destination (100%), ETA 0, cannot advance further.
    comp = client.post(f"/api/deliveries/{did}/complete", headers=_auth(trk_env["delivery_ops"])).json()
    assert comp["progress_percent"] == 100
    snap_done = client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["cust_a"])).json()
    assert snap_done["order_status"] == "DELIVERED"
    assert snap_done["eta_min_minutes"] == 0
    assert snap_done["eta_max_minutes"] == 0
    assert snap_done["simulated_latitude"] == pytest.approx(snap_done["destination_latitude"], abs=1e-5)
    assert snap_done["simulated_longitude"] == pytest.approx(snap_done["destination_longitude"], abs=1e-5)
    assert all(st["state"] == "completed" for st in snap_done["timeline"])
    assert client.post(f"/api/deliveries/{did}/advance-location", headers=_auth(trk_env["delivery_ops"])).status_code == 409


def test_cancelled_order_stops_movement_and_eta_is_non_negative(
    client: TestClient, user_clean_db: Session, trk_env: dict[str, str]
) -> None:
    dish = _veg_dish(user_clean_db, "R001")
    order = _place_order(client, trk_env["cust_a"], dish.id)
    oid = order["order_id"]
    client.post(f"/api/orders/{oid}/cancel", headers=_auth(trk_env["cust_a"]), json={"reason": "Plan changed"})

    snap = client.get(f"/api/orders/{oid}/tracking", headers=_auth(trk_env["cust_a"])).json()
    assert snap["order_status"] == "CANCELLED"
    assert snap["timeline"][-1]["state"] == "terminal"
    assert snap["eta_min_minutes"] is None

    # Unit check: ETA helper never produces negative values even with tiny/zero distance.
    low, high, rem, _label = compute_dynamic_eta(
        order_status="OUT_FOR_DELIVERY",
        delivery_status="IN_TRANSIT",
        pickup_lat=12.97,
        pickup_lng=77.59,
        dest_lat=12.97,
        dest_lng=77.59,
        partner_lat=12.97,
        partner_lng=77.59,
        base_eta_minutes=1,
        speed_kmh=22.0,
    )
    assert low is not None and low >= 1 and high is not None and high >= low and rem == 0
    assert next_transit_fraction(0.25) == 0.5
    assert next_transit_fraction(0.90) == 0.90
    assert estimate_route_progress(12.0, 77.0, 12.1, 77.1, 12.05, 77.05) == pytest.approx(0.5, abs=1e-4)


def test_sse_stream_snapshot_and_event_bus_cleanup(
    client: TestClient, user_clean_db: Session, trk_env: dict[str, str]
) -> None:
    dish = _veg_dish(user_clean_db, "R001")
    order = _place_order(client, trk_env["cust_a"], dish.id)
    oid = uuid.UUID(order["order_id"])

    # Verify event bus subscribe/publish/unsubscribe cleans up cleanly.
    async def _check_bus() -> None:
        bus = TrackingEventBus()
        q, sub = bus.subscribe(oid)
        assert bus.subscriber_count(oid) == 1
        evt_id = bus.publish(oid, "order_accepted")
        item = await asyncio.wait_for(q.get(), timeout=1.0)
        assert item["event_id"] == evt_id
        bus.unsubscribe(oid, sub)
        assert bus.subscriber_count(oid) == 0

    asyncio.run(_check_bus())

    # Cancel order right after so SSE emits snapshot and terminates cleanly.
    client.post(f"/api/orders/{oid}/cancel", headers=_auth(trk_env["cust_a"]))
    with client.stream("GET", f"/api/orders/{oid}/events", headers=_auth(trk_env["cust_a"])) as resp:
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        body = "".join(resp.iter_text())
    assert "event: snapshot" in body
    assert '"order_status": "CANCELLED"' in body
    assert tracking_bus.subscriber_count(oid) == 0


def test_reorder_creates_fresh_cart_with_live_guardrails(
    client: TestClient, user_clean_db: Session, trk_env: dict[str, str]
) -> None:
    # Non-veg user orders a non-veg dish, then switches profile to veg -> reorder MUST skip it!
    nonveg_dish = user_clean_db.scalar(
        select(Dish).join(Restaurant).where(Restaurant.is_open.is_(True), Dish.veg_type == "nonveg")
    )
    assert nonveg_dish is not None
    tok = _make_customer(client, diet="nonveg")
    order = _place_order(client, tok, nonveg_dish.id)

    # Switch profile to strict veg.
    client.put("/api/profile", headers=_auth(tok), json={"diet": "veg"})
    res = client.post(f"/api/orders/{order['order_id']}/reorder", headers=_auth(tok))
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["added_count"] == 0
    assert len(data["skipped_items"]) == 1

    # Another user cannot reorder someone else's order.
    assert client.post(f"/api/orders/{order['order_id']}/reorder", headers=_auth(trk_env["cust_b"])).status_code == 404

    # Eligible veg reorder populates a fresh active cart cleanly.
    veg_dish = _veg_dish(user_clean_db, "R001")
    v_order = _place_order(client, trk_env["cust_a"], veg_dish.id)
    v_res = client.post(f"/api/orders/{v_order['order_id']}/reorder", headers=_auth(trk_env["cust_a"]))
    assert v_res.status_code == 200, v_res.text
    assert v_res.json()["added_count"] == 1
    assert v_res.json()["cart"]["items"][0]["dish_id"] == veg_dish.id


def test_timeline_consistency_legacy_flag_and_state_guard(
    client: TestClient, user_clean_db: Session, trk_env: dict[str, str]
) -> None:
    from app.commerce.errors import CommerceError
    from app.commerce.orders import transition_order_status
    from app.delivery.service import _build_eight_stage_timeline

    # 1. Impossible combo (delivery record at ASSIGNED, order forged to DELIVERED):
    #    delivery-derived stages MUST NOT mark Picked up / On the way / Delivered complete!
    dish = _veg_dish(user_clean_db, "R001")
    order_dict = _place_order(client, trk_env["cust_a"], dish.id)
    oid = order_dict["order_id"]
    _mark_paid(user_clean_db, oid)
    client.post(f"/api/restaurant/orders/{oid}/accept", headers=_auth(trk_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{oid}/prepare", headers=_auth(trk_env["op_r001"]))
    ready = client.post(f"/api/restaurant/orders/{oid}/ready", headers=_auth(trk_env["op_r001"])).json()
    did = ready["delivery"]["id"]

    # Backend guard prevents order advancing to OUT_FOR_DELIVERY before delivery pickup.
    with pytest.raises(CommerceError) as exc:
        transition_order_status(user_clean_db, uuid.UUID(oid), "OUT_FOR_DELIVERY")
    assert exc.value.code == "INVALID_DELIVERY_STATE"

    # Unit check: even if order row were forced to DELIVERED while delivery stayed ASSIGNED,
    # timeline stays strictly consistent (no pending stage before a completed stage!).
    order_row = user_clean_db.get(Order, uuid.UUID(oid))
    del_row = user_clean_db.get(Delivery, uuid.UUID(did))
    assert order_row is not None and del_row is not None
    order_row.status = "DELIVERED"
    steps, is_legacy = _build_eight_stage_timeline(order_row, del_row)
    assert is_legacy is False
    seen_pending = False
    for st in steps:
        if st.state == "pending":
            seen_pending = True
        elif seen_pending:
            raise AssertionError(f"Non-pending stage {st.key} appeared after pending stage!")
    user_clean_db.rollback()

    # 2. Legacy pre-Phase-7 order with NO delivery row and status=DELIVERED:
    #    marks all mandatory preceding stages completed + sets timeline_is_legacy=True.
    legacy_order = _place_order(client, trk_env["cust_b"], dish.id)
    l_row = user_clean_db.get(Order, uuid.UUID(legacy_order["order_id"]))
    assert l_row is not None
    l_row.status = "DELIVERED"
    user_clean_db.commit()
    l_snap = client.get(
        f"/api/orders/{legacy_order['order_id']}/tracking", headers=_auth(trk_env["cust_b"])
    ).json()
    assert l_snap["timeline_is_legacy"] is True
    assert all(st["state"] == "completed" for st in l_snap["timeline"])


def test_location_confirmation_waypoints_and_operator_gps_updates(
    client: TestClient, user_clean_db: Session, trk_env: dict[str, str]
) -> None:
    dish = _veg_dish(user_clean_db, "R001")

    # 1. Order without saved coords -> destination_is_approximate=True, simulated disclosure.
    approx_order = _place_order(client, trk_env["cust_a"], dish.id)
    s_approx = client.get(
        f"/api/orders/{approx_order['order_id']}/tracking", headers=_auth(trk_env["cust_a"])
    ).json()
    assert s_approx["destination_is_approximate"] is True
    assert s_approx["is_live_gps"] is False
    assert s_approx["tracking_mode_label"] == "SIMULATED DEMO TRACKING"
    assert len(s_approx["route_waypoints"]) == 11
    for wlat, wlng in s_approx["route_waypoints"]:
        assert -90 <= wlat <= 90 and -180 <= wlng <= 180

    # 2. User saves confirmed coordinates + address while preserving existing profile fields.
    prof_before = client.get("/api/profile", headers=_auth(trk_env["cust_a"])).json()
    updated = client.put(
        "/api/profile",
        headers=_auth(trk_env["cust_a"]),
        json={
            "address": "42 Residency Road, Bengaluru",
            "latitude": 12.9719,
            "longitude": 77.6042,
        },
    )
    assert updated.status_code == 200, updated.text
    prof_after = updated.json()
    assert prof_after["diet"] == prof_before["diet"]
    assert prof_after["allergens"] == prof_before["allergens"]
    assert prof_after["city"] == prof_before["city"]
    assert prof_after["latitude"] == pytest.approx(12.9719, abs=1e-5)

    confirmed_order = _place_order(client, trk_env["cust_a"], dish.id)
    c_oid = confirmed_order["order_id"]
    s_conf = client.get(f"/api/orders/{c_oid}/tracking", headers=_auth(trk_env["cust_a"])).json()
    assert s_conf["destination_is_approximate"] is False
    assert s_conf["destination_address"] == "42 Residency Road, Bengaluru"

    # 3. Authenticated operator GPS update endpoint.
    _mark_paid(user_clean_db, c_oid)
    client.post(f"/api/restaurant/orders/{c_oid}/accept", headers=_auth(trk_env["op_r001"]))
    client.post(f"/api/restaurant/orders/{c_oid}/prepare", headers=_auth(trk_env["op_r001"]))
    ready = client.post(f"/api/restaurant/orders/{c_oid}/ready", headers=_auth(trk_env["op_r001"])).json()
    did = ready["delivery"]["id"]

    # Unauthorized roles rejected.
    assert (
        client.post(
            f"/api/deliveries/{did}/location",
            headers=_auth(trk_env["cust_a"]),
            json={"latitude": 12.97, "longitude": 77.60},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/deliveries/{did}/location",
            headers=_auth(trk_env["op_r001"]),
            json={"latitude": 12.97, "longitude": 77.60},
        ).status_code
        == 403
    )
    # Out-of-bounds coordinates rejected.
    assert (
        client.post(
            f"/api/deliveries/{did}/location",
            headers=_auth(trk_env["delivery_ops"]),
            json={"latitude": 999.0, "longitude": 77.60},
        ).status_code
        == 422
    )

    client.post(f"/api/deliveries/{did}/pickup", headers=_auth(trk_env["delivery_ops"]))
    client.post(f"/api/deliveries/{did}/start", headers=_auth(trk_env["delivery_ops"]))

    gps_ok = client.post(
        f"/api/deliveries/{did}/location",
        headers=_auth(trk_env["delivery_ops"]),
        json={"latitude": 12.9705, "longitude": 77.5999, "accuracy_meters": 14.5, "source": "gps"},
    )
    assert gps_ok.status_code == 200, gps_ok.text
    snap_gps = client.get(f"/api/orders/{c_oid}/tracking", headers=_auth(trk_env["cust_a"])).json()
    assert snap_gps["is_live_gps"] is True
    assert snap_gps["location_source"] == "operator_reported"
    assert snap_gps["tracking_mode_label"] == "OPERATOR-REPORTED LOCATION (UNATTESTED)"
    assert snap_gps["location_accuracy_meters"] == pytest.approx(14.5, abs=0.1)

    # After completion, further GPS updates are rejected cleanly.
    client.post(f"/api/deliveries/{did}/complete", headers=_auth(trk_env["delivery_ops"]))
    assert (
        client.post(
            f"/api/deliveries/{did}/location",
            headers=_auth(trk_env["delivery_ops"]),
            json={"latitude": 12.9719, "longitude": 77.6042},
        ).status_code
        == 409
    )
