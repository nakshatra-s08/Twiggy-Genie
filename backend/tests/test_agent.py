"""Phase 3 Genie agent, SSE streaming, multi-turn persistence, and confirmation guard tests."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from google.genai import types
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.gemini_client import AgentFunctionCall, AgentStreamChunk
from app.agent.orchestrator import stream_agent_turn
from app.agent.prompts import build_system_prompt
from app.agent.routes import get_llm_provider
from app.agent.tool_adapter import EXACT_TOOL_NAMES, get_gemini_tool_declarations
from app.commerce.errors import CommerceError
from app.database.models import ConversationMessage, Dish, Order, UserProfile
from app.mcp.server import EXPECTED_MCP_TOOLS


class _ScriptedTurn:
    """One scripted streaming LLM step made of genuine incremental chunks."""

    def __init__(
        self,
        *,
        text_chunks: list[str] | None = None,
        function_calls: list[AgentFunctionCall] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.text_chunks = list(text_chunks or [])
        self.function_calls = list(function_calls or [])
        self.error = error


class _ScriptedStreamingLLM:
    """Deterministic mocked streaming LLM provider (zero paid Gemini calls)."""

    def __init__(self, turns: list[_ScriptedTurn]) -> None:
        self._turns = list(turns)
        self.calls: list[dict[str, Any]] = []
        self.closed_count = 0

    def stream_turn(
        self, *, system_prompt: str, contents: list[Any], allow_tools: bool = True
    ) -> Iterator[AgentStreamChunk]:
        self.calls.append(
            {"system_prompt": system_prompt, "contents": list(contents), "allow_tools": allow_tools}
        )
        turn = self._turns.pop(0) if self._turns else _ScriptedTurn(text_chunks=["All set."])

        def _gen() -> Iterator[AgentStreamChunk]:
            try:
                for piece in turn.text_chunks:
                    yield AgentStreamChunk(
                        text_delta=piece,
                        raw_parts=[types.Part.from_text(text=piece)],
                    )
                if turn.error is not None:
                    raise turn.error
                if turn.function_calls:
                    yield AgentStreamChunk(
                        function_calls=turn.function_calls,
                        raw_parts=[
                            types.Part.from_function_call(name=fc.name, args=fc.args)
                            for fc in turn.function_calls
                        ],
                    )
            finally:
                self.closed_count += 1

        return _gen()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _eval_token(
    client: TestClient, *, diet: str = "veg", allergens: list[str] | None = None, city: str = "Bengaluru"
) -> str:
    import os

    resp = client.post(
        "/api/eval/token",
        headers={"X-Eval-Key": os.environ["EVAL_API_KEY"]},
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": 500},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for frame in raw.split("\n\n"):
        frame = frame.strip()
        if not frame:
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_agent_exposes_exact_eight_tools_and_no_high_value_approval_tool() -> None:
    assert set(EXACT_TOOL_NAMES) == set(EXPECTED_MCP_TOOLS)
    assert len(EXACT_TOOL_NAMES) == 8
    declared = get_gemini_tool_declarations()
    declared_names = [d["name"] for d in declared]
    assert set(declared_names) == set(EXPECTED_MCP_TOOLS)
    assert "confirm_high_value" not in declared_names
    for d in declared:
        props = (d.get("parameters") or {}).get("properties", {})
        assert "user_id" not in props


def test_system_prompt_contains_profile_and_injection_defense() -> None:
    prof = UserProfile(
        diet="jain",
        allergens=["peanut", "dairy"],
        city="Pune",
        address="42 FC Road, Pune",
        default_budget=Decimal("350.00"),
    )
    prompt = build_system_prompt(prof)
    assert "jain" in prompt
    assert "peanut, dairy" in prompt
    assert "UNTRUSTED DATA" in prompt
    assert "Approve ₹X" in prompt
    assert "NEVER call place_order in the same turn" in prompt


def test_conversation_crud_and_strict_user_isolation(
    client: TestClient, user_clean_db: Session
) -> None:
    tok_a = _eval_token(client)
    tok_b = _eval_token(client)

    # Create
    created = client.post(
        "/api/agent/conversations",
        headers=_auth(tok_a),
        json={"title": "Dinner search"},
    )
    assert created.status_code == 201, created.text
    conv_id = created.json()["id"]

    # User A sees it; User B cannot list, read, stream, or delete it
    assert any(c["id"] == conv_id for c in client.get("/api/agent/conversations", headers=_auth(tok_a)).json())
    assert all(c["id"] != conv_id for c in client.get("/api/agent/conversations", headers=_auth(tok_b)).json())
    assert client.get(f"/api/agent/conversations/{conv_id}", headers=_auth(tok_b)).status_code == 404
    assert client.delete(f"/api/agent/conversations/{conv_id}", headers=_auth(tok_b)).status_code == 404

    stream_b = client.post(
        f"/api/agent/conversations/{conv_id}/messages/stream",
        headers=_auth(tok_b),
        json={"content": "hello"},
    )
    events_b = _parse_sse(stream_b.text)
    assert events_b[0][0] == "error"
    assert events_b[0][1]["code"] == "NOT_FOUND"

    # User A deletes cleanly
    assert client.delete(f"/api/agent/conversations/{conv_id}", headers=_auth(tok_a)).status_code == 204
    assert client.get(f"/api/agent/conversations/{conv_id}", headers=_auth(tok_a)).status_code == 404


def test_agent_sse_search_add_preview_duplicate_and_same_turn_guard(
    client: TestClient, user_clean_db: Session
) -> None:
    tok = _eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]

    # Turn 1: search + menu + add_to_cart + preview + malicious same-turn place_order attempt!
    mocked = _ScriptedStreamingLLM(
        [
            _ScriptedTurn(
                function_calls=[
                    AgentFunctionCall(id="c1", name="search_restaurants", args={"city": "Bengaluru", "cuisine": "South Indian"}),
                ]
            ),
            _ScriptedTurn(
                function_calls=[
                    AgentFunctionCall(id="c2", name="get_menu", args={"restaurant_id": "R001"}),
                ]
            ),
            _ScriptedTurn(
                function_calls=[
                    AgentFunctionCall(id="c3", name="add_to_cart", args={"dish_id": "D0001", "quantity": 1}),
                    AgentFunctionCall(id="c4", name="add_to_cart", args={"dish_id": "D0002", "quantity": 1}),  # nonveg -> must fail!
                ]
            ),
            _ScriptedTurn(
                function_calls=[
                    AgentFunctionCall(id="c5", name="preview_order", args={}),
                ]
            ),
            _ScriptedTurn(
                function_calls=[
                    # Same-turn autonomous place_order MUST be blocked in code!
                    AgentFunctionCall(id="c6", name="place_order", args={"confirmation_id": "attempt-bypass"}),
                ]
            ),
            _ScriptedTurn(
                text_chunks=[
                    "I added Mysore Masala Dosa (D0001). ",
                    "Please confirm the preview ",
                    "to place your order.",
                ]
            ),
        ]
    )
    client.app.dependency_overrides[get_llm_provider] = lambda: mocked  # type: ignore[attr-defined]
    try:
        r1 = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Order spicy South Indian veg food", "client_message_id": "turn-1"},
        )
        assert r1.status_code == 200
        events = _parse_sse(r1.text)
        names = [e[0] for e in events]

        assert "message_start" in names
        assert "tool_start" in names
        assert "tool_result" in names
        assert "tool_error" in names
        assert "cart_updated" in names
        assert "order_preview" in names
        assert "approval_required" in names
        assert "message_delta" in names
        assert "message_complete" in names
        assert "order_placed" not in names  # Same-turn guard held!

        # Verify tool_error caught both nonveg violation and same-turn guard
        error_codes = [d["error"]["code"] for n, d in events if n == "tool_error"]
        assert "DIET_VIOLATION" in error_codes
        assert "EXPLICIT_CONFIRMATION_REQUIRED" in error_codes

        # Verify confirmation tokens are never leaked inside tool trace args
        for ev_name, ev_data in events:
            if ev_name in {"tool_start", "tool_result", "tool_error"}:
                args = ev_data.get("args") or {}
                assert "confirmation_id" not in args
                assert "high_value_confirmation_id" not in args

        # Verify 0 orders placed in DB
        assert user_clean_db.scalars(select(Order)).all() == []

        # Extract valid confirmation_id from preview event
        preview_ev = next(d["preview"] for n, d in events if n == "order_preview")
        conf_id = preview_ev["confirmation_id"]

        # Duplicate client_message_id rejected without re-executing tools
        dup = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Order spicy South Indian veg food", "client_message_id": "turn-1"},
        )
        dup_events = _parse_sse(dup.text)
        assert dup_events[0][0] == "error"
        assert dup_events[0][1]["code"] == "DUPLICATE_MESSAGE"

        # Turn 2: explicit user approval in a subsequent turn succeeds!
        mocked_turn2 = _ScriptedStreamingLLM(
            [
                _ScriptedTurn(
                    function_calls=[
                        AgentFunctionCall(id="c7", name="place_order", args={"confirmation_id": conf_id}),
                    ]
                ),
                _ScriptedTurn(text_chunks=["Your order ", "has been placed!"]),
            ]
        )
        client.app.dependency_overrides[get_llm_provider] = lambda: mocked_turn2  # type: ignore[attr-defined]
        r2 = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Yes, please place the order", "client_message_id": "turn-2"},
        )
        events2 = _parse_sse(r2.text)
        assert any(n == "order_placed" for n, _ in events2)
        # Verify prior history was forwarded to Turn 2
        assert len(mocked_turn2.calls[0]["contents"]) >= 3

        # Conversation detail persists both turns and tool traces
        detail = client.get(f"/api/agent/conversations/{conv_id}", headers=_auth(tok)).json()
        assert len(detail["messages"]) == 4  # u1, a1, u2, a2
        assert len(detail["messages"][1]["tool_events"]) == 6
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]


def test_agent_high_value_preview_and_explicit_ui_approval_flow(
    client: TestClient, user_clean_db: Session
) -> None:
    dish = user_clean_db.get(Dish, "D0001")
    assert dish is not None
    orig_price = dish.price
    try:
        dish.price = Decimal("500.00")
        user_clean_db.commit()

        tok = _eval_token(client, diet="veg", city="Bengaluru")
        conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]

        # Add 5 x ₹500 = ₹2,500 (> ₹2,000)
        client.post("/api/cart/items", headers=_auth(tok), json={"dish_id": "D0001", "quantity": 5})

        mocked_preview = _ScriptedStreamingLLM(
            [
                _ScriptedTurn(function_calls=[AgentFunctionCall(id="p1", name="preview_order", args={})]),
                _ScriptedTurn(text_chunks=["Your total is ₹2,500.00 — ", "please approve using the button."]),
            ]
        )
        client.app.dependency_overrides[get_llm_provider] = lambda: mocked_preview  # type: ignore[attr-defined]
        r_prev = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Preview my order"},
        )
        ev_prev = _parse_sse(r_prev.text)
        preview = next(d["preview"] for n, d in ev_prev if n == "order_preview")
        assert preview["requires_high_value_confirmation"] is True
        assert "high_value_confirmation_id" not in preview
        conf_id = preview["confirmation_id"]

        # Agent attempts place_order WITHOUT UI high-value approval -> MUST FAIL
        mocked_blocked = _ScriptedStreamingLLM(
            [
                _ScriptedTurn(
                    function_calls=[AgentFunctionCall(id="b1", name="place_order", args={"confirmation_id": conf_id})]
                ),
                _ScriptedTurn(text_chunks=["I still need your explicit high-value approval."]),
            ]
        )
        client.app.dependency_overrides[get_llm_provider] = lambda: mocked_blocked  # type: ignore[attr-defined]
        r_blk = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Just place it anyway"},
        )
        ev_blk = _parse_sse(r_blk.text)
        assert any(
            n == "tool_error" and d["error"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"
            for n, d in ev_blk
        )

        # User explicitly clicks approval control -> calls POST /api/orders/confirm-high-value
        approval = client.post(
            "/api/orders/confirm-high-value",
            headers=_auth(tok),
            json={"confirmation_id": conf_id, "approved_total": "2500.00"},
        )
        assert approval.status_code == 200, approval.text
        hv_token = approval.json()["high_value_confirmation_id"]

        # Now user confirms final placement via chat carrying explicit approval token
        mocked_place = _ScriptedStreamingLLM(
            [
                _ScriptedTurn(
                    function_calls=[AgentFunctionCall(id="pl1", name="place_order", args={"confirmation_id": conf_id})]
                ),
                _ScriptedTurn(text_chunks=["Order placed!"]),
            ]
        )
        client.app.dependency_overrides[get_llm_provider] = lambda: mocked_place  # type: ignore[attr-defined]
        r_ok = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={
                "content": "Place the approved order now",
                "high_value_confirmation_id": hv_token,
            },
        )
        ev_ok = _parse_sse(r_ok.text)
        assert any(n == "order_placed" for n, _ in ev_ok)
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]
        dish_restore = user_clean_db.get(Dish, "D0001")
        if dish_restore is not None:
            dish_restore.price = orig_price
            user_clean_db.commit()


def test_agent_returns_clean_error_when_gemini_key_missing(
    client: TestClient, user_clean_db: Session
) -> None:
    tok = _eval_token(client)
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]
    from app.config import get_settings

    settings = get_settings()
    orig_key = settings.gemini_api_key
    settings.gemini_api_key = None
    try:
        r = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Find me dinner"},
        )
        events = _parse_sse(r.text)
        assert any(n == "error" and d["code"] == "AGENT_NOT_CONFIGURED" for n, d in events)
    finally:
        settings.gemini_api_key = orig_key


def test_gemini_error_mapping_and_secret_redaction(caplog) -> None:
    from app.agent.gemini_client import _map_gemini_error, _sanitize_error_detail

    class _FakeProviderError(Exception):
        def __init__(self, msg: str, code: int, status: str) -> None:
            super().__init__(msg)
            self.code = code
            self.status = status

    # Secret redaction
    scrubbed = _sanitize_error_detail("bad key AQ.AbCdEfGhIjKlMnOpQrStUvWxYz and Bearer tok123")
    assert "AQ.AbCdEf" not in scrubbed
    assert "tok123" not in scrubbed
    assert "[REDACTED]" in scrubbed

    # Status mappings
    e404 = _map_gemini_error(_FakeProviderError("no longer available", 404, "NOT_FOUND"), "gemini-2.5-flash")
    assert e404.code == "LLM_MODEL_UNAVAILABLE" and e404.status_code == 502

    e401 = _map_gemini_error(_FakeProviderError("invalid key", 401, "UNAUTHENTICATED"), "m")
    assert e401.code == "LLM_AUTH_ERROR" and e401.status_code == 502

    e429 = _map_gemini_error(_FakeProviderError("quota exceeded", 429, "RESOURCE_EXHAUSTED"), "m")
    assert e429.code == "LLM_RATE_LIMIT" and e429.status_code == 429

    e503 = _map_gemini_error(_FakeProviderError("high demand", 503, "UNAVAILABLE"), "m")
    assert e503.code == "LLM_UNAVAILABLE" and e503.status_code == 503

    e400 = _map_gemini_error(_FakeProviderError("bad arg", 400, "INVALID_ARGUMENT"), "m")
    assert e400.code == "LLM_INVALID_REQUEST" and e400.status_code == 502


def test_agent_deduplicates_identical_search_calls_within_turn(
    client: TestClient, user_clean_db: Session
) -> None:
    tok = _eval_token(client, diet="veg", city="Bengaluru")
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]

    mocked = _ScriptedStreamingLLM(
        [
            _ScriptedTurn(
                function_calls=[
                    AgentFunctionCall(id="s1", name="search_restaurants", args={"city": "Bengaluru", "cuisine": "South Indian"}),
                    AgentFunctionCall(id="s2", name="search_restaurants", args={"cuisine": "South Indian", "city": "Bengaluru"}),
                ]
            ),
            _ScriptedTurn(text_chunks=["Here is ", "**Chaat Hub** (`R001`)."]),
        ]
    )
    client.app.dependency_overrides[get_llm_provider] = lambda: mocked  # type: ignore[attr-defined]
    try:
        resp = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Find South Indian veg"},
        )
        events = _parse_sse(resp.text)
        search_results = [d for n, d in events if n == "tool_result" and d["name"] == "search_restaurants"]
        # Executed only ONCE despite identical duplicate call emitted by model!
        assert len(search_results) == 1
        assert search_results[0]["data"]["restaurants"][0]["display_name"]
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]


def test_genuine_incremental_streaming_preserves_provider_chunk_boundaries(
    client: TestClient, user_clean_db: Session
) -> None:
    tok = _eval_token(client, diet="veg", city="Bengaluru")
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]

    # Exact chunk boundaries deliberately shorter/longer than legacy _chunk_text(28)
    expected_chunks = ["Hi!", " Here are ", "spicy options from **Tadka Cafe** (`R073`)."]
    mocked = _ScriptedStreamingLLM(
        [
            _ScriptedTurn(
                function_calls=[AgentFunctionCall(id="s1", name="search_restaurants", args={"city": "Bengaluru"})],
            ),
            _ScriptedTurn(text_chunks=expected_chunks),
        ]
    )
    client.app.dependency_overrides[get_llm_provider] = lambda: mocked  # type: ignore[attr-defined]
    try:
        resp = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Find food"},
        )
        events = _parse_sse(resp.text)
        deltas = [d["delta"] for n, d in events if n == "message_delta"]
        assert deltas == expected_chunks
        complete_ev = next(d["message"] for n, d in events if n == "message_complete")
        assert complete_ev["content"] == "".join(expected_chunks)
        assert mocked.closed_count == 2
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]


def test_streaming_error_and_cancellation_do_not_corrupt_conversation_state(
    client: TestClient, user_clean_db: Session
) -> None:
    import uuid
    from app.config import get_settings

    tok = _eval_token(client, diet="veg", city="Bengaluru")
    me = client.get("/api/auth/me", headers=_auth(tok)).json()
    user_id = uuid.UUID(me["user"]["id"])
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]

    # 1. Provider error mid-stream emits clean error event and leaves NO partial assistant message
    mocked_err = _ScriptedStreamingLLM(
        [
            _ScriptedTurn(
                text_chunks=["Partial chunk "],
                error=CommerceError("LLM_UNAVAILABLE", "Temporary outage", status_code=503),
            )
        ]
    )
    client.app.dependency_overrides[get_llm_provider] = lambda: mocked_err  # type: ignore[attr-defined]
    try:
        resp = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "First message", "client_message_id": "err-turn"},
        )
        events = _parse_sse(resp.text)
        assert any(n == "error" and d["code"] == "LLM_UNAVAILABLE" for n, d in events)
        assert not any(n == "message_complete" for n, _ in events)
        msgs = user_clean_db.scalars(
            select(ConversationMessage).where(ConversationMessage.conversation_id == uuid.UUID(conv_id))
        ).all()
        assert [m.role for m in msgs] == ["user"]
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]

    # 2. Client disconnects/cancels mid-stream (generator.close()) -> closes SDK stream, no partial assistant row
    mocked_cancel = _ScriptedStreamingLLM(
        [_ScriptedTurn(text_chunks=["chunk-1 ", "chunk-2 ", "chunk-3"])]
    )
    gen = stream_agent_turn(
        session=user_clean_db,
        user_id=user_id,
        conversation_id=uuid.UUID(conv_id),
        user_content="Cancelled message",
        settings=get_settings(),
        client_message_id="cancel-turn",
        llm_provider=mocked_cancel,
    )
    first_frame = next(gen)  # message_start
    second_frame = next(gen)  # first message_delta
    assert "message_start" in first_frame
    assert "chunk-1" in second_frame
    gen.close()  # simulate client abort
    assert mocked_cancel.closed_count == 1
    msgs_after = user_clean_db.scalars(
        select(ConversationMessage).where(ConversationMessage.conversation_id == uuid.UUID(conv_id))
    ).all()
    assert all(m.role == "user" for m in msgs_after)
    assert len(msgs_after) == 2


def test_same_turn_confirmation_guard_is_order_independent(
    client: TestClient, user_clean_db: Session
) -> None:
    """All four batch orderings involving add_to_cart/preview_order + place_order must block placement."""
    tok = _eval_token(client, diet="veg", city="Bengaluru")
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]

    # Seed cart with a valid item and mint a real valid confirmation_id so the ONLY reason
    # place_order fails is the order-independent same-turn confirmation guard!
    client.post("/api/cart/items", headers=_auth(tok), json={"dish_id": "D0001", "quantity": 1})
    valid_conf = client.post("/api/orders/preview", headers=_auth(tok)).json()["confirmation_id"]

    cases = [
        ("add_then_place", [
            AgentFunctionCall(id="a1", name="add_to_cart", args={"dish_id": "D0001", "quantity": 1}),
            AgentFunctionCall(id="p1", name="place_order", args={"confirmation_id": valid_conf}),
        ]),
        ("place_then_add", [
            AgentFunctionCall(id="p2", name="place_order", args={"confirmation_id": valid_conf}),
            AgentFunctionCall(id="a2", name="add_to_cart", args={"dish_id": "D0001", "quantity": 1}),
        ]),
        ("preview_then_place", [
            AgentFunctionCall(id="v3", name="preview_order", args={}),
            AgentFunctionCall(id="p3", name="place_order", args={"confirmation_id": valid_conf}),
        ]),
        ("place_then_preview", [
            AgentFunctionCall(id="p4", name="place_order", args={"confirmation_id": valid_conf}),
            AgentFunctionCall(id="v4", name="preview_order", args={}),
        ]),
    ]

    try:
        for idx, (label, batch) in enumerate(cases):
            mocked = _ScriptedStreamingLLM(
                [
                    _ScriptedTurn(function_calls=batch),
                    _ScriptedTurn(text_chunks=["Please confirm before placing."]),
                ]
            )
            client.app.dependency_overrides[get_llm_provider] = lambda m=mocked: m  # type: ignore[attr-defined]
            resp = client.post(
                f"/api/agent/conversations/{conv_id}/messages/stream",
                headers=_auth(tok),
                json={"content": f"Attempt {label}", "client_message_id": f"ord-{idx}"},
            )
            events = _parse_sse(resp.text)
            assert not any(n == "order_placed" for n, _ in events), f"{label} placed an order!"
            assert any(
                n == "tool_error"
                and d["name"] == "place_order"
                and d["error"]["code"] == "EXPLICIT_CONFIRMATION_REQUIRED"
                for n, d in events
            ), f"{label} did not trigger EXPLICIT_CONFIRMATION_REQUIRED!"
            # Refresh confirmation_id after add_to_cart invalidated the prior one
            latest_preview = client.post("/api/orders/preview", headers=_auth(tok)).json()
            valid_conf = latest_preview["confirmation_id"]
            assert user_clean_db.scalars(select(Order)).all() == []

        # Separate subsequent user turn with valid confirmation ID succeeds!
        mocked_ok = _ScriptedStreamingLLM(
            [
                _ScriptedTurn(
                    function_calls=[
                        AgentFunctionCall(id="ok1", name="place_order", args={"confirmation_id": valid_conf})
                    ]
                ),
                _ScriptedTurn(text_chunks=["Order confirmed."]),
            ]
        )
        client.app.dependency_overrides[get_llm_provider] = lambda: mocked_ok  # type: ignore[attr-defined]
        resp_ok = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Yes, confirm my order now", "client_message_id": "ord-final"},
        )
        events_ok = _parse_sse(resp_ok.text)
        assert any(n == "order_placed" for n, _ in events_ok)
        assert len(user_clean_db.scalars(select(Order)).all()) == 1
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]


def test_agent_deduplicates_identical_get_menu_calls_within_turn(
    client: TestClient, user_clean_db: Session
) -> None:
    tok = _eval_token(client, diet="veg", city="Bengaluru")
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]

    mocked = _ScriptedStreamingLLM(
        [
            _ScriptedTurn(
                function_calls=[
                    AgentFunctionCall(id="m1", name="get_menu", args={"restaurant_id": "R001"}),
                    AgentFunctionCall(id="m2", name="get_menu", args={"restaurant_id": "R001"}),
                ]
            ),
            _ScriptedTurn(text_chunks=["Checked **Chaat Hub** (`R001`)."]),
        ]
    )
    client.app.dependency_overrides[get_llm_provider] = lambda: mocked  # type: ignore[attr-defined]
    try:
        resp = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Show R001 menu"},
        )
        events = _parse_sse(resp.text)
        menu_results = [d for n, d in events if n == "tool_result" and d["name"] == "get_menu"]
        assert len(menu_results) == 1
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]


def test_step_limit_triggers_tool_less_final_synthesis(
    client: TestClient, user_clean_db: Session
) -> None:
    from app.config import get_settings

    tok = _eval_token(client, diet="veg", city="Bengaluru")
    conv_id = client.post("/api/agent/conversations", headers=_auth(tok), json={}).json()["id"]
    max_steps = get_settings().agent_max_tool_steps

    # Exhaust every allowed tool step with distinct read calls, then verify synthesis runs with allow_tools=False
    turns = [
        _ScriptedTurn(
            function_calls=[
                AgentFunctionCall(id=f"s{i}", name="search_restaurants", args={"city": "Bengaluru", "limit": i + 1})
            ]
        )
        for i in range(max_steps)
    ]
    turns.append(_ScriptedTurn(text_chunks=["Based on retrieved results, ", "here is a summary."]))
    mocked = _ScriptedStreamingLLM(turns)
    client.app.dependency_overrides[get_llm_provider] = lambda: mocked  # type: ignore[attr-defined]
    try:
        resp = client.post(
            f"/api/agent/conversations/{conv_id}/messages/stream",
            headers=_auth(tok),
            json={"content": "Find me dinner"},
        )
        events = _parse_sse(resp.text)
        assert mocked.calls[-1]["allow_tools"] is False
        assert all(c["allow_tools"] is True for c in mocked.calls[:-1])
        complete = next(d["message"] for n, d in events if n == "message_complete")
        assert complete["content"] == "Based on retrieved results, here is a summary."
        assert "maximum number of tool steps" not in complete["content"].lower()
    finally:
        client.app.dependency_overrides.pop(get_llm_provider, None)  # type: ignore[attr-defined]


def test_gemini_retry_backoff_transient_only_and_no_mid_stream_retry() -> None:
    from types import SimpleNamespace
    from app.agent.gemini_client import GeminiLLMProvider, compute_retry_delay_seconds
    from app.config import get_settings

    class _FakeErr(Exception):
        def __init__(self, msg: str, code: int, retry_after: str | None = None) -> None:
            super().__init__(msg)
            self.code = code
            self.status = str(code)
            self.response = SimpleNamespace(headers={"Retry-After": retry_after}) if retry_after else None

    # Delay honors Retry-After and clamps to max
    assert compute_retry_delay_seconds(0, base_seconds=1.0, max_seconds=5.0, retry_after_hint=2.5) == 2.5
    assert compute_retry_delay_seconds(0, base_seconds=1.0, max_seconds=5.0, retry_after_hint=99.0) == 5.0
    assert 0.5 <= compute_retry_delay_seconds(0, base_seconds=1.0, max_seconds=10.0) <= 1.0
    assert 2.0 <= compute_retry_delay_seconds(2, base_seconds=1.0, max_seconds=10.0) <= 4.0

    sleeps: list[float] = []
    settings = get_settings().model_copy(
        update={
            "gemini_api_key": "fake-key-for-unit-test",
            "gemini_max_retries": 2,
            "gemini_retry_base_seconds": 0.5,
            "gemini_retry_max_seconds": 4.0,
        }
    )
    provider = GeminiLLMProvider(settings, sleep_fn=sleeps.append)

    def _ok_resp(text: str):
        return SimpleNamespace(
            candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(text=text, function_call=None, thought=False)]))]
        )

    # 1. Transient 429 (with Retry-After) + 503 recover before any chunk yielded
    attempts = {"n": 0}
    def _flaky_stream(**kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise _FakeErr("rate limited", 429, retry_after="1.5")
        if attempts["n"] == 2:
            raise _FakeErr("high demand", 503)
        return iter([_ok_resp("Recovered!")])

    provider._client.models.generate_content_stream = _flaky_stream  # type: ignore[method-assign]
    out = list(provider.stream_turn(system_prompt="sys", contents=[]))
    assert [c.text_delta for c in out] == ["Recovered!"]
    assert attempts["n"] == 3
    assert len(sleeps) == 2 and sleeps[0] == 1.5

    # 2. Permanent 401/400/404 are NEVER retried
    for code in (400, 401, 404):
        sleeps.clear()
        calls = {"n": 0}
        def _perm(**kwargs):
            calls["n"] += 1
            raise _FakeErr("permanent error", code)
        provider._client.models.generate_content_stream = _perm  # type: ignore[method-assign]
        try:
            list(provider.stream_turn(system_prompt="sys", contents=[]))
            raise AssertionError(f"Expected CommerceError for {code}")
        except CommerceError:
            assert calls["n"] == 1
            assert sleeps == []

    # 3. Mid-stream 503 AFTER first chunk emitted MUST NOT retry (prevents duplicate deltas/tools)
    sleeps.clear()
    mid_calls = {"n": 0}
    def _mid_fail(**kwargs):
        mid_calls["n"] += 1
        def _gen():
            yield _ok_resp("first-")
            raise _FakeErr("dropped mid-stream", 503)
        return _gen()

    provider._client.models.generate_content_stream = _mid_fail  # type: ignore[method-assign]
    collected: list[str] = []
    try:
        for ch in provider.stream_turn(system_prompt="sys", contents=[]):
            collected.append(ch.text_delta)
        raise AssertionError("Expected mid-stream failure")
    except CommerceError as exc:
        assert exc.code == "LLM_UNAVAILABLE"
        assert collected == ["first-"]
        assert mid_calls["n"] == 1
        assert sleeps == []
