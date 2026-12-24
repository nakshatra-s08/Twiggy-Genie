"""MCP Streamable HTTP integration, authentication, isolation, and tool-contract tests."""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx2
import jwt
import uvicorn
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database.models import User
from app.main import create_app
from app.mcp.server import EXPECTED_MCP_TOOLS


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _LiveServer:
    """Runs FastAPI + mounted /mcp server in a background thread for real HTTP MCP tests."""

    def __init__(self, app) -> None:
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> _LiveServer:
        self.thread.start()
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                resp = httpx2.get(f"{self.base_url}/health", timeout=1.0)
                if resp.status_code == 200:
                    return self
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("Live Uvicorn server failed to start")

    def __exit__(self, *args) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5)


def _eval_token(base_url: str, *, diet: str = "veg", allergens: list[str] | None = None) -> str:
    import os

    resp = httpx2.post(
        f"{base_url}/api/eval/token",
        headers={"X-Eval-Key": os.environ["EVAL_API_KEY"]},
        json={"diet": diet, "allergens": allergens or [], "city": "Bengaluru", "budget": 500},
        timeout=15.0,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _parse_tool_payload(result) -> dict:
    assert not result.is_error, f"Unexpected MCP tool error: {result}"
    if result.structured_content is not None:
        return dict(result.structured_content)
    assert result.content, "Empty MCP tool response"
    return json.loads(result.content[0].text)


def test_mcp_auth_rejects_missing_invalid_expired_and_inactive(
    client: TestClient, user_clean_db: Session
) -> None:
    # Missing token
    r_missing = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r_missing.status_code == 401

    # Invalid token
    r_invalid = client.post(
        "/mcp",
        headers={"Authorization": "Bearer not.a.real.jwt"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r_invalid.status_code == 401

    # Expired token
    settings = get_settings()
    now = datetime.now(UTC)
    expired = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "iat": int((now - timedelta(hours=2)).timestamp()),
            "exp": int((now - timedelta(hours=1)).timestamp()),
            "jti": uuid.uuid4().hex,
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    r_expired = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {expired}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r_expired.status_code == 401

    # Inactive user token
    import os

    tok_resp = client.post(
        "/api/eval/token",
        headers={"X-Eval-Key": os.environ["EVAL_API_KEY"]},
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    )
    token = tok_resp.json()["token"]
    uid = uuid.UUID(client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()["user"]["id"])
    user = user_clean_db.scalar(select(User).where(User.id == uid))
    assert user is not None
    user.is_active = False
    user_clean_db.commit()

    r_inactive = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert r_inactive.status_code == 401


def test_mcp_exact_eight_tools_end_to_end_and_isolation(
    seeded_engine, user_clean_db: Session, test_db_url: str
) -> None:
    app = create_app()

    with _LiveServer(app) as srv:
        token_a = _eval_token(srv.base_url, diet="veg", allergens=["peanut"])
        token_b = _eval_token(srv.base_url, diet="veg", allergens=[])

        async def _run() -> None:
            client_a = httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {token_a}"},
                timeout=30.0,
            )
            client_b = httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {token_b}"},
                timeout=30.0,
            )
            async with client_a, client_b:
                async with (
                    streamable_http_client(f"{srv.base_url}/mcp", http_client=client_a) as (ra, wa),
                    ClientSession(ra, wa) as session_a,
                ):
                    await session_a.initialize()

                    # 1. Exact 8 tools registered
                    tools_resp = await session_a.list_tools()
                    tool_names = {t.name for t in tools_resp.tools}
                    assert tool_names == set(EXPECTED_MCP_TOOLS), f"Got tools: {tool_names}"
                    assert len(tools_resp.tools) == 8

                    # 2. Verify NO tool accepts user_id and every tool has input/output schemas
                    for tool in tools_resp.tools:
                        assert tool.input_schema is not None, f"{tool.name} missing input_schema"
                        assert tool.output_schema is not None, f"{tool.name} missing output_schema"
                        props = (tool.input_schema or {}).get("properties", {})
                        assert "user_id" not in props, f"{tool.name} must not accept user_id"

                    # 3. search_restaurants
                    sr = _parse_tool_payload(
                        await session_a.call_tool(
                            "search_restaurants",
                            {"city": "Bengaluru", "cuisine": "South Indian"},
                        )
                    )
                    assert sr["total_found"] >= 1
                    assert all(r["is_open"] for r in sr["restaurants"])

                    # 4. get_menu (R001)
                    menu = _parse_tool_payload(
                        await session_a.call_tool("get_menu", {"restaurant_id": "R001"})
                    )
                    assert menu["restaurant"]["id"] == "R001"
                    assert any(d["id"] == "D0001" for d in menu["dishes"])

                    # 5. add_to_cart (D0001 -> eligible)
                    cart_after_add = _parse_tool_payload(
                        await session_a.call_tool(
                            "add_to_cart", {"dish_id": "D0001", "quantity": 1}
                        )
                    )
                    assert cart_after_add["items"][0]["dish_id"] == "D0001"

                    # 6. Guardrail via MCP: nonveg dish D0002 rejected with isError=True
                    nv_err = await session_a.call_tool(
                        "add_to_cart", {"dish_id": "D0002", "quantity": 1}
                    )
                    assert nv_err.is_error is True

                    # 7. view_cart & strict rejection of unexpected identity override args
                    cart_view = _parse_tool_payload(await session_a.call_tool("view_cart", {}))
                    assert len(cart_view["items"]) == 1

                    bad_override = await session_a.call_tool(
                        "view_cart", {"user_id": "00000000-0000-0000-0000-000000000000"}
                    )
                    assert bad_override.is_error is True

                    bad_search_arg = await session_a.call_tool(
                        "search_restaurants",
                        {"city": "Bengaluru", "user_id": "00000000-0000-0000-0000-000000000000"},
                    )
                    assert bad_search_arg.is_error is True

                    # 8. preview_order
                    preview = _parse_tool_payload(await session_a.call_tool("preview_order", {}))
                    conf_id = preview["confirmation_id"]
                    assert conf_id

                    # 9. Cross-user isolation via User B MCP session
                    async with (
                        streamable_http_client(f"{srv.base_url}/mcp", http_client=client_b) as (rb, wb),
                        ClientSession(rb, wb) as session_b,
                    ):
                        await session_b.initialize()
                        cart_b = _parse_tool_payload(await session_b.call_tool("view_cart", {}))
                        assert cart_b["items"] == []

                        steal = await session_b.call_tool(
                            "place_order", {"confirmation_id": conf_id}
                        )
                        assert steal.is_error is True

                    # 10. place_order (User A)
                    placed = _parse_tool_payload(
                        await session_a.call_tool("place_order", {"confirmation_id": conf_id})
                    )
                    order_id = placed["order_id"]
                    assert placed["status"] == "PLACED"

                    # 11. Replay rejected
                    replay = await session_a.call_tool(
                        "place_order", {"confirmation_id": conf_id}
                    )
                    assert replay.is_error is True

                    # 12. track_order
                    tracked = _parse_tool_payload(
                        await session_a.call_tool("track_order", {"order_id": order_id})
                    )
                    assert tracked["order_id"] == order_id
                    assert tracked["status"] == "PLACED"

                    # 13. Cross-user track/cancel denied
                    async with (
                        streamable_http_client(f"{srv.base_url}/mcp", http_client=client_b) as (rb, wb),
                        ClientSession(rb, wb) as session_b,
                    ):
                        await session_b.initialize()
                        assert (
                            await session_b.call_tool("track_order", {"order_id": order_id})
                        ).is_error is True
                        assert (
                            await session_b.call_tool("cancel_order", {"order_id": order_id})
                        ).is_error is True

                    # 14. cancel_order (User A)
                    cancelled = _parse_tool_payload(
                        await session_a.call_tool(
                            "cancel_order",
                            {"order_id": order_id, "reason": "MCP test cancel"},
                        )
                    )
                    assert cancelled["status"] == "CANCELLED"

        asyncio.run(_run())
