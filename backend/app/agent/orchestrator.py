"""Multi-turn Genie agent orchestrator with SSE streaming, tool traces, and confirmation guards."""

from __future__ import annotations

import json
import uuid
from collections.abc import Generator
from typing import Any

from google.genai import types
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agent.gemini_client import (
    AgentFunctionCall,
    AgentLLMProvider,
    GeminiLLMProvider,
    build_function_response_content,
    build_genai_history,
)
from app.agent.prompts import build_system_prompt
from app.agent.schemas import (
    ConversationDetailResponse,
    ConversationMessageResponse,
    ConversationSummaryResponse,
)
from app.agent.tool_adapter import TOOL_LABELS, _sanitize_args, execute_commerce_tool
from app.commerce.errors import CommerceError
from app.config import Settings
from app.database.models import Conversation, ConversationMessage, UserProfile, utc_now


def format_sse(event: str, payload: dict[str, Any]) -> str:
    """Serialize one Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"


# --- Conversation CRUD (strictly user-scoped) ---


def create_conversation(
    session: Session, user_id: uuid.UUID, title: str | None = None
) -> ConversationDetailResponse:
    conv = Conversation(
        user_id=user_id,
        title=(title.strip()[:160] if title and title.strip() else "New conversation"),
    )
    session.add(conv)
    session.commit()
    session.refresh(conv)
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[],
    )


def list_conversations(
    session: Session, user_id: uuid.UUID
) -> list[ConversationSummaryResponse]:
    convs = list(
        session.scalars(
            select(Conversation)
            .where(Conversation.user_id == user_id)
            .order_by(Conversation.updated_at.desc())
        ).all()
    )
    summaries: list[ConversationSummaryResponse] = []
    for conv in convs:
        msg_count = int(
            session.scalar(
                select(func.count(ConversationMessage.id)).where(
                    ConversationMessage.conversation_id == conv.id,
                    ConversationMessage.user_id == user_id,
                )
            )
            or 0
        )
        last_msg = session.scalar(
            select(ConversationMessage.content)
            .where(
                ConversationMessage.conversation_id == conv.id,
                ConversationMessage.user_id == user_id,
            )
            .order_by(ConversationMessage.created_at.desc())
            .limit(1)
        )
        preview = (last_msg[:100] + "…") if last_msg and len(last_msg) > 100 else last_msg
        summaries.append(
            ConversationSummaryResponse(
                id=conv.id,
                title=conv.title,
                message_count=msg_count,
                last_message_preview=preview,
                created_at=conv.created_at,
                updated_at=conv.updated_at,
            )
        )
    return summaries


def get_conversation(
    session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> ConversationDetailResponse:
    conv = session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    if conv is None:
        raise CommerceError("NOT_FOUND", "Conversation not found", status_code=404)

    messages = list(
        session.scalars(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conv.id,
                ConversationMessage.user_id == user_id,
            )
            .order_by(ConversationMessage.created_at.asc())
        ).all()
    )
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[ConversationMessageResponse.model_validate(m) for m in messages],
    )


def delete_conversation(
    session: Session, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> None:
    conv = session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    if conv is None:
        raise CommerceError("NOT_FOUND", "Conversation not found", status_code=404)
    session.delete(conv)
    session.commit()


def stream_agent_turn(
    *,
    session: Session,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    user_content: str,
    settings: Settings,
    client_message_id: str | None = None,
    llm_provider: AgentLLMProvider | None = None,
    high_value_confirmation_id: str | None = None,
) -> Generator[str, None, None]:
    """Run one multi-turn Genie agent step and yield typed SSE frames."""
    conv = session.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id,
            Conversation.user_id == user_id,
        )
    )
    if conv is None:
        yield format_sse(
            "error",
            {"code": "NOT_FOUND", "message": "Conversation not found"},
        )
        return

    # Duplicate submission protection via client_message_id.
    if client_message_id:
        existing_user_msg = session.scalar(
            select(ConversationMessage).where(
                ConversationMessage.conversation_id == conv.id,
                ConversationMessage.user_id == user_id,
                ConversationMessage.client_message_id == client_message_id,
            )
        )
        if existing_user_msg is not None:
            yield format_sse(
                "error",
                {
                    "code": "DUPLICATE_MESSAGE",
                    "message": "This message has already been submitted and will not be re-executed.",
                },
            )
            return

    profile = session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    system_prompt = build_system_prompt(profile)

    # Load prior conversation history before persisting the new user turn.
    prior_rows = list(
        session.scalars(
            select(ConversationMessage)
            .where(
                ConversationMessage.conversation_id == conv.id,
                ConversationMessage.user_id == user_id,
            )
            .order_by(ConversationMessage.created_at.desc())
            .limit(settings.agent_history_limit)
        ).all()
    )
    prior_rows.reverse()

    # Persist user message immediately (atomic with title initialization on first turn).
    user_msg = ConversationMessage(
        conversation_id=conv.id,
        user_id=user_id,
        role="user",
        content=user_content,
        tool_events=[],
        client_message_id=client_message_id,
    )
    try:
        if not prior_rows and conv.title == "New conversation":
            conv.title = user_content[:72].strip()
        conv.updated_at = utc_now()
        session.add(user_msg)
        session.add(conv)
        session.commit()
    except IntegrityError:
        session.rollback()
        yield format_sse(
            "error",
            {
                "code": "DUPLICATE_MESSAGE",
                "message": "This message has already been submitted and will not be re-executed.",
            },
        )
        return

    assistant_msg_id = str(uuid.uuid4())
    yield format_sse(
        "message_start",
        {
            "conversation_id": str(conv.id),
            "message_id": assistant_msg_id,
        },
    )

    try:
        provider = llm_provider if llm_provider is not None else GeminiLLMProvider(settings)
    except CommerceError as err:
        yield format_sse("error", err.to_payload())
        return

    history_pairs = [(row.role, row.content) for row in prior_rows]
    history_pairs.append(("user", user_content))
    contents: list[Any] = list(build_genai_history(history_pairs))

    tool_events_log: list[dict[str, Any]] = []
    read_tool_cache: dict[str, Any] = {}
    mutated_or_previewed_this_turn = False
    emitted_text_parts: list[str] = []
    hit_step_limit = False

    try:
        for _step in range(settings.agent_max_tool_steps):
            step_fn_calls: list[AgentFunctionCall] = []
            step_raw_parts: list[Any] = []
            step_had_text = False

            stream_iter = provider.stream_turn(
                system_prompt=system_prompt, contents=contents, allow_tools=True
            )
            try:
                for chunk in stream_iter:
                    if chunk.text_delta:
                        # Separate prose emitted across distinct tool-call iterations cleanly.
                        if not step_had_text and emitted_text_parts and not emitted_text_parts[-1].endswith("\n"):
                            sep = "\n\n"
                            emitted_text_parts.append(sep)
                            yield format_sse("message_delta", {"delta": sep})
                        step_had_text = True
                        emitted_text_parts.append(chunk.text_delta)
                        yield format_sse("message_delta", {"delta": chunk.text_delta})
                    if chunk.function_calls:
                        step_fn_calls.extend(chunk.function_calls)
                    if chunk.raw_parts:
                        step_raw_parts.extend(chunk.raw_parts)
            finally:
                close_fn = getattr(stream_iter, "close", None)
                if callable(close_fn):
                    close_fn()

            if not step_fn_calls:
                break

            # Append model's streamed tool-call turn before sending function responses back.
            if step_raw_parts:
                contents.append(types.Content(role="model", parts=step_raw_parts))

            # ORDER-INDEPENDENT CONFIRMATION GUARD:
            # Inspect the ENTIRE batch BEFORE executing any tool call. If the batch contains
            # add_to_cart or preview_order, block every place_order in this batch regardless
            # of call ordering, and retain the guard for all subsequent iterations this turn.
            batch_has_cart_or_preview = any(
                c.name in {"add_to_cart", "preview_order"} for c in step_fn_calls
            )
            block_place_order_this_step = (
                mutated_or_previewed_this_turn or batch_has_cart_or_preview
            )

            fn_responses: list[tuple[AgentFunctionCall, dict[str, Any]]] = []
            for call in step_fn_calls:
                safe_args = _sanitize_args(call.args)
                label = TOOL_LABELS.get(call.name, "Working on your request")
                call_id = call.id or uuid.uuid4().hex[:12]

                # Deduplicate identical read-only search_restaurants / get_menu calls within one turn.
                dedup_key: str | None = None
                if call.name in {"search_restaurants", "get_menu"}:
                    dedup_key = f"{call.name}:" + json.dumps(safe_args, sort_keys=True, default=str)
                    cached_result = read_tool_cache.get(dedup_key)
                    if cached_result is not None:
                        fn_responses.append(
                            (
                                call,
                                {
                                    "ok": cached_result.ok,
                                    "cached_duplicate": True,
                                    "note": f"Identical {call.name} call already executed in this turn; reusing result.",
                                    **(
                                        {"result": cached_result.data}
                                        if cached_result.ok
                                        else {"error": cached_result.error}
                                    ),
                                },
                            )
                        )
                        continue

                yield format_sse(
                    "tool_start",
                    {
                        "call_id": call_id,
                        "name": call.name,
                        "label": label,
                        "status": "running",
                        "args": safe_args,
                    },
                )

                # If user clicked explicit high-value approval in UI, attach it only for place_order.
                exec_args = dict(call.args)
                if call.name == "place_order" and high_value_confirmation_id and not exec_args.get("high_value_confirmation_id"):
                    exec_args["high_value_confirmation_id"] = high_value_confirmation_id

                result = execute_commerce_tool(
                    session=session,
                    user_id=user_id,
                    settings=settings,
                    name=call.name,
                    raw_args=exec_args,
                    same_turn_guard_blocked=(
                        call.name == "place_order" and block_place_order_this_step
                    ),
                )

                if dedup_key is not None:
                    read_tool_cache[dedup_key] = result

                if call.name in {"add_to_cart", "preview_order"} and result.ok:
                    mutated_or_previewed_this_turn = True

                if result.ok:
                    event_record = {
                        "call_id": call_id,
                        "name": call.name,
                        "label": label,
                        "status": "completed",
                        "args": safe_args,
                        "summary": result.summary,
                        "data": result.data,
                        "error": None,
                    }
                    tool_events_log.append(event_record)
                    yield format_sse("tool_result", event_record)

                    if call.name in {"add_to_cart", "view_cart"} and result.data is not None:
                        yield format_sse("cart_updated", {"cart": result.data})
                    elif call.name == "preview_order" and result.data is not None:
                        yield format_sse("order_preview", {"preview": result.data})
                        yield format_sse(
                            "approval_required",
                            {
                                "confirmation_id": result.data.get("confirmation_id"),
                                "total": result.data.get("total"),
                                "requires_high_value_confirmation": bool(
                                    result.data.get("requires_high_value_confirmation")
                                ),
                                "expires_at": result.data.get("expires_at"),
                            },
                        )
                    elif call.name == "place_order" and result.data is not None:
                        yield format_sse("order_placed", {"order": result.data})
                        yield format_sse(
                            "order_status",
                            {
                                "order_id": result.data.get("order_id"),
                                "status": result.data.get("status"),
                            },
                        )
                    elif call.name in {"track_order", "cancel_order"} and result.data is not None:
                        yield format_sse(
                            "order_status",
                            {
                                "order_id": result.data.get("order_id"),
                                "status": result.data.get("status"),
                                "order": result.data if call.name == "track_order" else None,
                            },
                        )

                    fn_responses.append((call, {"ok": True, "result": result.data}))
                else:
                    event_record = {
                        "call_id": call_id,
                        "name": call.name,
                        "label": label,
                        "status": "failed",
                        "args": safe_args,
                        "summary": result.summary,
                        "data": None,
                        "error": result.error,
                    }
                    tool_events_log.append(event_record)
                    yield format_sse("tool_error", event_record)
                    fn_responses.append((call, {"ok": False, "error": result.error}))

            contents.append(build_function_response_content(fn_responses))
        else:
            hit_step_limit = True

        # Bounded tool-less final synthesis turn: when the step cap is reached, let Gemini
        # summarize ONLY the real tool results already gathered (no further tool calls allowed).
        if hit_step_limit and not emitted_text_parts and tool_events_log:
            contents.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "Tool step limit reached for this turn. Using ONLY the tool results "
                                "already retrieved above, provide a clear, concise, honest answer "
                                "now. Do not invent any restaurant, dish, price, or ETA. If no safe "
                                "matching option was found, explain why and suggest one helpful next step. "
                                "Never imply an order was placed."
                            )
                        )
                    ],
                )
            )
            synth_iter = provider.stream_turn(
                system_prompt=system_prompt, contents=contents, allow_tools=False
            )
            try:
                for chunk in synth_iter:
                    if chunk.text_delta:
                        emitted_text_parts.append(chunk.text_delta)
                        yield format_sse("message_delta", {"delta": chunk.text_delta})
            finally:
                close_fn = getattr(synth_iter, "close", None)
                if callable(close_fn):
                    close_fn()
    except CommerceError as err:
        session.rollback()
        yield format_sse("error", err.to_payload())
        return
    except GeneratorExit:
        # Client cancelled/disconnected mid-stream: leave conversation free of partial assistant rows.
        session.rollback()
        return
    except Exception:
        session.rollback()
        yield format_sse(
            "error",
            {
                "code": "AGENT_ERROR",
                "message": "Genie ran into an unexpected error. Please try again.",
            },
        )
        return

    if hit_step_limit and not emitted_text_parts:
        limit_msg = (
            "I reached the maximum number of tool steps for this request. "
            "Please let me know how you'd like to proceed."
        )
        emitted_text_parts.append(limit_msg)
        yield format_sse("message_delta", {"delta": limit_msg})

    final_text = "".join(emitted_text_parts).strip()
    if not final_text:
        final_text = "Done! Let me know what you'd like to do next."
        yield format_sse("message_delta", {"delta": final_text})

    # Persist assistant turn + complete tool trace only after stream finishes cleanly.
    assistant_msg = ConversationMessage(
        id=uuid.UUID(assistant_msg_id),
        conversation_id=conv.id,
        user_id=user_id,
        role="assistant",
        content=final_text,
        tool_events=tool_events_log,
    )
    conv.updated_at = utc_now()
    session.add(assistant_msg)
    session.add(conv)
    session.commit()

    yield format_sse(
        "message_complete",
        {
            "conversation_id": str(conv.id),
            "message": {
                "id": str(assistant_msg.id),
                "conversation_id": str(conv.id),
                "role": "assistant",
                "content": final_text,
                "tool_events": tool_events_log,
                "created_at": assistant_msg.created_at.isoformat(),
            },
        },
    )
