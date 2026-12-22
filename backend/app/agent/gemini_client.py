"""Gemini API client wrapper using official google-genai SDK with injectable interface."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from google import genai
from google.genai import types

from app.agent.tool_adapter import get_gemini_tool_declarations
from app.commerce.errors import CommerceError
from app.config import Settings

logger = logging.getLogger(__name__)

_SECRET_SCRUB_RE = re.compile(
    r"(AIza[0-9A-Za-z_-]{10,}|AQ\.[0-9A-Za-z_.-]{10,}|Bearer\s+\S+|api[_-]?key=\S+)",
    re.IGNORECASE,
)


def _sanitize_error_detail(message: str) -> str:
    """Redact potential API keys, bearer tokens, or query secrets from log messages."""
    return _SECRET_SCRUB_RE.sub("[REDACTED]", message)[:500]


@dataclass
class AgentFunctionCall:
    id: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentModelTurn:
    text: str = ""
    function_calls: list[AgentFunctionCall] = field(default_factory=list)
    raw_content: Any | None = None


class AgentLLMProvider(Protocol):
    """Injectable LLM interface enabling deterministic mocked unit/integration tests."""

    def generate_turn(
        self,
        *,
        system_prompt: str,
        contents: list[Any],
    ) -> AgentModelTurn: ...


def _to_genai_tool() -> types.Tool:
    declarations = [
        types.FunctionDeclaration(
            name=d["name"],
            description=d["description"],
            parameters=d["parameters"],
        )
        for d in get_gemini_tool_declarations()
    ]
    return types.Tool(function_declarations=declarations)


def _map_gemini_error(exc: Exception, model: str) -> CommerceError:
    """Log safe server-side diagnostics and map provider errors to clean codes."""
    exc_class = type(exc).__name__
    provider_code = getattr(exc, "code", None)
    provider_status = getattr(exc, "status", None)
    sanitized_detail = _sanitize_error_detail(str(exc))

    logger.error(
        "Gemini request failed: model=%s exc=%s code=%s status=%s detail=%s",
        model,
        exc_class,
        provider_code,
        provider_status,
        sanitized_detail,
    )

    lower = sanitized_detail.lower()
    if provider_code in (401, 403) or "unauthenticated" in lower or "api key not valid" in lower:
        return CommerceError(
            "LLM_AUTH_ERROR",
            "AI provider authentication failed. Please check the server API key configuration.",
            status_code=502,
        )
    if provider_code == 404 or "not_found" in lower or "no longer available" in lower:
        return CommerceError(
            "LLM_MODEL_UNAVAILABLE",
            "The configured AI model is unavailable for this API key. Please contact the administrator.",
            status_code=502,
        )
    if (
        provider_code == 429
        or "rate limit" in lower
        or "quota" in lower
        or "resource_exhausted" in lower
    ):
        return CommerceError(
            "LLM_RATE_LIMIT",
            "Genie is temporarily rate-limited by the AI provider. Please retry in a few seconds.",
            status_code=429,
        )
    if provider_code == 400 or "invalid_argument" in lower:
        return CommerceError(
            "LLM_INVALID_REQUEST",
            "Genie could not process this request with the AI provider.",
            status_code=502,
        )
    if provider_code in (503, 504) or "unavailable" in lower or "timeout" in lower:
        return CommerceError(
            "LLM_UNAVAILABLE",
            "The AI provider is temporarily unavailable. Please try again shortly.",
            status_code=503,
        )
    return CommerceError(
        "LLM_ERROR",
        "Genie encountered an error while communicating with the AI provider.",
        status_code=502,
    )


class GeminiLLMProvider:
    """Production Gemini API provider backed by google-genai SDK."""

    def __init__(self, settings: Settings) -> None:
        if not settings.gemini_api_key or not settings.gemini_api_key.strip():
            raise CommerceError(
                "AGENT_NOT_CONFIGURED",
                "GEMINI_API_KEY is not configured on the backend server. "
                "Add it to backend/.env to enable live Genie responses.",
                status_code=503,
            )
        self._model = settings.gemini_model
        self._client = genai.Client(api_key=settings.gemini_api_key.strip())
        self._tools = [_to_genai_tool()]

    def generate_turn(
        self,
        *,
        system_prompt: str,
        contents: list[Any],
    ) -> AgentModelTurn:
        try:
            config = types.GenerateContentConfig(
                system_instruction=system_prompt,
                tools=self._tools,
                temperature=0.2,
            )
            response = self._client.models.generate_content(
                model=self._model,
                contents=contents,
                config=config,
            )
        except Exception as exc:
            raise _map_gemini_error(exc, self._model) from exc

        if not response or not getattr(response, "candidates", None):
            logger.error("Gemini returned empty candidates: model=%s", self._model)
            raise CommerceError(
                "LLM_INVALID_RESPONSE",
                "AI provider returned an empty response.",
                status_code=502,
            )

        candidate = response.candidates[0]
        content = getattr(candidate, "content", None)
        parts = list(getattr(content, "parts", None) or [])

        text_chunks: list[str] = []
        fn_calls: list[AgentFunctionCall] = []
        for idx, part in enumerate(parts):
            p_text = getattr(part, "text", None)
            if p_text:
                text_chunks.append(p_text)
            fc = getattr(part, "function_call", None)
            if fc is not None and getattr(fc, "name", None):
                fc_id = getattr(fc, "id", None) or f"fc-{idx}"
                fc_args = dict(getattr(fc, "args", None) or {})
                fn_calls.append(AgentFunctionCall(id=fc_id, name=fc.name, args=fc_args))

        return AgentModelTurn(
            text="".join(text_chunks),
            function_calls=fn_calls,
            raw_content=content,
        )


def build_genai_history(messages: list[tuple[str, str]]) -> list[types.Content]:
    """Convert persisted (role, content) rows into Gemini Content history."""
    contents: list[types.Content] = []
    for role, text in messages:
        genai_role = "model" if role == "assistant" else "user"
        contents.append(
            types.Content(role=genai_role, parts=[types.Part.from_text(text=text)])
        )
    return contents


def build_function_response_content(
    responses: list[tuple[AgentFunctionCall, dict[str, Any]]],
) -> types.Content:
    """Wrap executed tool results as a Gemini tool-response Content turn."""
    parts = [
        types.Part.from_function_response(
            name=call.name,
            response=payload,
            id=call.id if call.id and not call.id.startswith("fc-") else None,
        )
        for call, payload in responses
    ]
    return types.Content(role="user", parts=parts)
