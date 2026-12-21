"""Domain exception types mapped cleanly to HTTP and MCP error responses."""

from __future__ import annotations

from typing import Any


class CommerceError(Exception):
    """Base error for business-rule failures in the commerce service layer."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details

    def to_payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
        }
