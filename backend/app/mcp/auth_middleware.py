"""Pure ASGI Bearer-JWT authentication middleware for the /mcp endpoint."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.types import ASGIApp, Receive, Scope, Send

from app.auth.security import TokenVerificationError, decode_access_token
from app.config import Settings
from app.database.models import User
from app.mcp.context import reset_current_mcp_user_id, set_current_mcp_user_id


async def _send_json_error(
    send: Send,
    status_code: int,
    code: str,
    message: str,
    *,
    www_authenticate: bool = False,
) -> None:
    body = json.dumps(
        {"error": {"code": code, "message": message, "details": None}}
    ).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if www_authenticate:
        headers.append((b"www-authenticate", b"Bearer"))
    await send({"type": "http.response.start", "status": status_code, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class MCPBearerAuthMiddleware:
    """Enforce Phase 1 JWT Bearer authentication on every HTTP call to the MCP app."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        settings_provider: Callable[[], Settings],
        session_factory_provider: Callable[[], sessionmaker[Session]],
    ) -> None:
        self.app = app
        self._settings_provider = settings_provider
        self._session_factory_provider = session_factory_provider

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Allow CORS preflight requests through untouched.
        if scope.get("method", "").upper() == "OPTIONS":
            await self.app(scope, receive, send)
            return

        raw_headers = dict(scope.get("headers") or [])
        auth_bytes = raw_headers.get(b"authorization")
        if not auth_bytes:
            await _send_json_error(
                send,
                401,
                "UNAUTHORIZED",
                "Missing Authorization Bearer header",
                www_authenticate=True,
            )
            return

        try:
            auth_header = auth_bytes.decode("utf-8")
        except UnicodeDecodeError:
            await _send_json_error(
                send,
                401,
                "UNAUTHORIZED",
                "Malformed Authorization header",
                www_authenticate=True,
            )
            return

        parts = auth_header.split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            await _send_json_error(
                send,
                401,
                "UNAUTHORIZED",
                "Authorization header must use Bearer scheme",
                www_authenticate=True,
            )
            return

        token_str = parts[1].strip()
        settings = self._settings_provider()

        try:
            payload = decode_access_token(token_str, settings)
        except TokenVerificationError as exc:
            await _send_json_error(
                send,
                401,
                "UNAUTHORIZED",
                str(exc),
                www_authenticate=True,
            )
            return

        user_id = uuid.UUID(payload["sub"])
        session_factory = self._session_factory_provider()
        with session_factory() as session:
            user_row = session.execute(
                select(User.id, User.is_active).where(User.id == user_id)
            ).first()
            if user_row is None or not user_row.is_active:
                await _send_json_error(
                    send,
                    401,
                    "UNAUTHORIZED",
                    "Authenticated user no longer exists or is inactive",
                    www_authenticate=True,
                )
                return

        ctx_token = set_current_mcp_user_id(user_id)
        normalized_scope = scope
        if scope.get("path") == "/mcp/":
            normalized_scope = dict(scope)
            normalized_scope["path"] = "/mcp"
        try:
            await self.app(normalized_scope, receive, send)
        finally:
            reset_current_mcp_user_id(ctx_token)
