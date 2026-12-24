"""Gemini API client wrapper using official google-genai SDK with streaming & bounded retry."""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Iterator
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
_RETRY_HINT_RE = re.compile(r"retry\s+(?:in|after)\s+(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)
_TRANSIENT_HTTP_CODES = frozenset({429, 503, 504})
_PERMANENT_HTTP_CODES = frozenset({400, 401, 403, 404})


def _sanitize_error_detail(message: str) -> str:
    """Redact potential API keys, bearer tokens, or query secrets from log messages."""
    return _SECRET_SCRUB_RE.sub("[REDACTED]", message)[:500]


def _is_transient_provider_error(exc: Exception) -> bool:
    """Return True strictly for transient rate-limit/availability/timeout failures."""
    code = getattr(exc, "code", None)
    if code in _PERMANENT_HTTP_CODES:
        return False
    if code in _TRANSIENT_HTTP_CODES:
        return True
    lower = str(exc).lower()
    if any(tok in lower for tok in ("unauthenticated", "api key not valid", "invalid_argument", "not_found", "no longer available")):
        return False
    return any(
        tok in lower
        for tok in ("resource_exhausted", "rate limit", "quota", "unavailable", "deadline_exceeded", "timed out", "timeout")
    )


def _extract_retry_after_seconds(exc: Exception) -> float | None:
    """Extract Retry-After header or provider retry hint when present."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                val = float(raw)
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
    match = _RETRY_HINT_RE.search(str(exc))
    if match:
        try:
            val = float(match.group(1))
            if val > 0:
                return val
        except ValueError:
            pass
    return None


def compute_retry_delay_seconds(
    attempt: int,
    *,
    base_seconds: float,
    max_seconds: float,
    retry_after_hint: float | None = None,
    jitter_fn=random.uniform,
) -> float:
    """Bounded exponential backoff with jitter, honoring Retry-After when supplied."""
    if retry_after_hint is not None and retry_after_hint > 0:
        return min(max_seconds, max(base_seconds * 0.25, retry_after_hint))
    exp_delay = min(max_seconds, base_seconds * (2**attempt))
    return max(0.05, exp_delay * jitter_fn(0.5, 1.0))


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


@dataclass
class AgentStreamChunk:
    """One incremental chunk yielded directly from the streaming LLM provider."""

    text_delta: str = ""
    function_calls: list[AgentFunctionCall] = field(default_factory=list)
    raw_parts: list[Any] = field(default_factory=list)


class AgentLLMProvider(Protocol):
    """Injectable streaming LLM interface for production Gemini and deterministic tests."""

    def stream_turn(
        self,
        *,
        system_prompt: str,
        contents: list[Any],
        allow_tools: bool = True,
    ) -> Iterator[AgentStreamChunk]: ...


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
    if provider_code in (503, 504) or "unavailable" in lower or "timeout" in lower or "timed out" in lower:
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
    """Production Gemini API provider backed by google-genai generate_content_stream.

    Reliability configuration (from Settings / env):
      - GEMINI_MAX_RETRIES (default 3, max 5): retries ONLY transient 429/503/504/timeout errors
        BEFORE any content chunk has been yielded downstream (never retries mid-stream to avoid
        duplicate deltas or duplicate tool executions).
      - GEMINI_RETRY_BASE_SECONDS (default 1.0s) / GEMINI_RETRY_MAX_SECONDS (default 12.0s):
        bounded exponential backoff with jitter, honoring Retry-After when available.
      - GEMINI_REQUEST_TIMEOUT_SECONDS (default 45.0s): passed via HttpOptions(timeout=ms).
    """

    def __init__(self, settings: Settings, *, sleep_fn=time.sleep) -> None:
        if not settings.gemini_api_key or not settings.gemini_api_key.strip():
            raise CommerceError(
                "AGENT_NOT_CONFIGURED",
                "GEMINI_API_KEY is not configured on the backend server. "
                "Add it to backend/.env to enable live Genie responses.",
                status_code=503,
            )
        self._model = settings.gemini_model
        self._max_retries = settings.gemini_max_retries
        self._retry_base = settings.gemini_retry_base_seconds
        self._retry_max = settings.gemini_retry_max_seconds
        self._timeout_ms = max(1000, int(settings.gemini_request_timeout_seconds * 1000))
        self._sleep = sleep_fn
        self._client = genai.Client(
            api_key=settings.gemini_api_key.strip(),
            http_options=types.HttpOptions(timeout=self._timeout_ms),
        )
        self._tools = [_to_genai_tool()]

    def stream_turn(
        self,
        *,
        system_prompt: str,
        contents: list[Any],
        allow_tools: bool = True,
    ) -> Iterator[AgentStreamChunk]:
        """Yield incremental text deltas and function calls as Gemini emits them."""
        config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=self._tools if allow_tools else None,
            temperature=0.2,
        )

        last_exc: Exception | None = None
        for attempt in range(self._max_retries + 1):
            saw_any_content = False
            fc_counter = 0
            stream = None
            try:
                stream = self._client.models.generate_content_stream(
                    model=self._model,
                    contents=contents,
                    config=config,
                )
                for response in stream:
                    candidates = getattr(response, "candidates", None) or []
                    if not candidates:
                        continue
                    content = getattr(candidates[0], "content", None)
                    parts = list(getattr(content, "parts", None) or [])
                    if not parts:
                        continue

                    chunk_text_parts: list[str] = []
                    chunk_calls: list[AgentFunctionCall] = []
                    chunk_raw_parts: list[Any] = []

                    for part in parts:
                        chunk_raw_parts.append(part)
                        is_thought = bool(getattr(part, "thought", False))
                        p_text = getattr(part, "text", None)
                        if p_text and not is_thought:
                            chunk_text_parts.append(p_text)
                        fc = getattr(part, "function_call", None)
                        if fc is not None and getattr(fc, "name", None):
                            fc_id = getattr(fc, "id", None) or f"fc-{fc_counter}"
                            fc_counter += 1
                            fc_args = dict(getattr(fc, "args", None) or {})
                            chunk_calls.append(
                                AgentFunctionCall(id=fc_id, name=fc.name, args=fc_args)
                            )

                    if chunk_text_parts or chunk_calls or chunk_raw_parts:
                        saw_any_content = True
                        yield AgentStreamChunk(
                            text_delta="".join(chunk_text_parts),
                            function_calls=chunk_calls,
                            raw_parts=chunk_raw_parts,
                        )
            except CommerceError:
                raise
            except Exception as exc:
                last_exc = exc
                can_retry = (
                    not saw_any_content
                    and attempt < self._max_retries
                    and _is_transient_provider_error(exc)
                )
                if not can_retry:
                    raise _map_gemini_error(exc, self._model) from exc

                delay = compute_retry_delay_seconds(
                    attempt,
                    base_seconds=self._retry_base,
                    max_seconds=self._retry_max,
                    retry_after_hint=_extract_retry_after_seconds(exc),
                )
                logger.warning(
                    "Transient Gemini failure before stream output; retrying "
                    "(model=%s attempt=%d/%d code=%s delay=%.2fs detail=%s)",
                    self._model,
                    attempt + 1,
                    self._max_retries,
                    getattr(exc, "code", None),
                    delay,
                    _sanitize_error_detail(str(exc)),
                )
                self._sleep(delay)
                continue
            finally:
                close_fn = getattr(stream, "close", None)
                if callable(close_fn):
                    close_fn()

            if not saw_any_content:
                logger.error("Gemini stream returned empty candidates: model=%s", self._model)
                raise CommerceError(
                    "LLM_INVALID_RESPONSE",
                    "AI provider returned an empty response.",
                    status_code=502,
                )
            return

        if last_exc is not None:  # pragma: no cover
            raise _map_gemini_error(last_exc, self._model) from last_exc

    def generate_turn(
        self,
        *,
        system_prompt: str,
        contents: list[Any],
        allow_tools: bool = True,
    ) -> AgentModelTurn:
        """Convenience non-streaming wrapper built on top of stream_turn."""
        text_parts: list[str] = []
        fn_calls: list[AgentFunctionCall] = []
        raw_parts: list[Any] = []
        for chunk in self.stream_turn(
            system_prompt=system_prompt, contents=contents, allow_tools=allow_tools
        ):
            if chunk.text_delta:
                text_parts.append(chunk.text_delta)
            if chunk.function_calls:
                fn_calls.extend(chunk.function_calls)
            if chunk.raw_parts:
                raw_parts.extend(chunk.raw_parts)
        raw_content = types.Content(role="model", parts=raw_parts) if raw_parts else None
        return AgentModelTurn(
            text="".join(text_parts),
            function_calls=fn_calls,
            raw_content=raw_content,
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
