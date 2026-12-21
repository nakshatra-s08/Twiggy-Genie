"""Authenticated Genie conversation and SSE streaming HTTP routes (/api/agent/*)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.agent.gemini_client import AgentLLMProvider
from app.agent.orchestrator import (
    create_conversation,
    delete_conversation,
    get_conversation,
    list_conversations,
    stream_agent_turn,
)
from app.agent.schemas import (
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationSummaryResponse,
    SendMessageRequest,
)
from app.auth.dependencies import get_current_user
from app.config import Settings, get_settings
from app.database.connection import get_db
from app.database.models import User

router = APIRouter(prefix="/api/agent", tags=["Genie Agent"])


def get_llm_provider() -> AgentLLMProvider | None:
    """FastAPI dependency hook (returns None in prod to construct GeminiLLMProvider lazily)."""
    return None


@router.post(
    "/conversations",
    response_model=ConversationDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new Genie conversation",
)
def new_conversation(
    payload: ConversationCreateRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    title = payload.title if payload is not None else None
    return create_conversation(db, current_user.id, title=title)


@router.get(
    "/conversations",
    response_model=list[ConversationSummaryResponse],
    summary="List conversations owned by the authenticated user",
)
def get_conversations(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ConversationSummaryResponse]:
    return list_conversations(db, current_user.id)


@router.get(
    "/conversations/{conversation_id}",
    response_model=ConversationDetailResponse,
    summary="Retrieve a conversation with full message and tool trace history",
)
def read_conversation(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    return get_conversation(db, current_user.id, conversation_id)


@router.delete(
    "/conversations/{conversation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a conversation owned by the authenticated user",
)
def remove_conversation(
    conversation_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    delete_conversation(db, current_user.id, conversation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/conversations/{conversation_id}/messages/stream",
    summary="Send a message to Genie and stream response + tool events via SSE",
)
def stream_message(
    conversation_id: uuid.UUID,
    payload: SendMessageRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    llm_provider: AgentLLMProvider | None = Depends(get_llm_provider),
) -> StreamingResponse:
    event_stream = stream_agent_turn(
        session=db,
        user_id=current_user.id,
        conversation_id=conversation_id,
        user_content=payload.content,
        settings=settings,
        client_message_id=payload.client_message_id,
        llm_provider=llm_provider,
        high_value_confirmation_id=payload.high_value_confirmation_id,
    )
    return StreamingResponse(
        event_stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
