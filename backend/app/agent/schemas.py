"""Pydantic v2 schemas for Genie conversations, messages, tool traces, and streaming."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ToolEventStatus = Literal["pending", "running", "completed", "failed"]


class ToolTraceEvent(BaseModel):
    call_id: str
    name: str
    label: str
    status: ToolEventStatus
    args: dict[str, Any] = Field(default_factory=dict)
    summary: str | None = None
    data: dict[str, Any] | None = None
    error: dict[str, Any] | None = None


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=160)

    @field_validator("title")
    @classmethod
    def _clean_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class ConversationMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    conversation_id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    tool_events: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime


class ConversationSummaryResponse(BaseModel):
    id: uuid.UUID
    title: str
    message_count: int
    last_message_preview: str | None = None
    created_at: datetime
    updated_at: datetime


class ConversationDetailResponse(BaseModel):
    id: uuid.UUID
    title: str
    created_at: datetime
    updated_at: datetime
    messages: list[ConversationMessageResponse] = Field(default_factory=list)


class SendMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(..., min_length=1, max_length=4000)
    client_message_id: str | None = Field(default=None, min_length=1, max_length=64)
    # Optional explicit confirmation metadata passed ONLY from user UI interactions
    # (never invented by the LLM; still strictly verified by the backend).
    high_value_confirmation_id: str | None = Field(default=None, max_length=64)

    @field_validator("content")
    @classmethod
    def _clean_content(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Message content must not be blank")
        return stripped
