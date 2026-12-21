"""Request-scoped authenticated user context for MCP tool executions."""

from __future__ import annotations

import uuid
from contextvars import ContextVar, Token

from app.commerce.errors import CommerceError

_current_mcp_user_id: ContextVar[uuid.UUID | None] = ContextVar(
    "twiggy_mcp_user_id", default=None
)


def set_current_mcp_user_id(user_id: uuid.UUID) -> Token[uuid.UUID | None]:
    """Bind authenticated user ID strictly for the duration of the current ASGI request."""
    return _current_mcp_user_id.set(user_id)


def reset_current_mcp_user_id(token: Token[uuid.UUID | None]) -> None:
    """Restore previous user ID context after request completes."""
    _current_mcp_user_id.reset(token)


def require_current_mcp_user_id() -> uuid.UUID:
    """Return authenticated user ID or fail closed if request is unauthenticated."""
    user_id = _current_mcp_user_id.get()
    if user_id is None:
        raise CommerceError(
            "UNAUTHORIZED",
            "Missing authenticated user context for MCP request.",
            status_code=401,
        )
    return user_id
