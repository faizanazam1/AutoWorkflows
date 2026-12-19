"""Provider adapters for the AI Node (ticket 04, spec "Node types"). Pure: no I/O.

Each provider is one pair of functions. `build_request` turns the Node's shared config into the
URL, headers and JSON body of the provider's request. `parse_response` turns the provider's answer
into an AiAnswer, or into an AiFailure the Node maps to a Step failure. The Node (nodes/ai.py) does
the credentials, the side effect, the HTTP call and the pacing. Nothing here touches a socket, so
every adapter is unit-tested on fixture dicts (tests/domain/test_ai_providers.py).

The four providers differ in four ways the adapters absorb: the endpoint and auth header, where
the output schema and the effort go, the stop reasons, and the error body. OpenAI and
openai_compatible share one adapter, because compatible servers implement Chat Completions.

Base URLs are module constants read at call time, so tests point them at a scripted server.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, cast
from urllib.parse import quote

from autoworkflows.domain.retries import http_status_retryable, parse_retry_after

ANTHROPIC_BASE_URL = "https://api.anthropic.com"
# The API version the Messages endpoint expects in the `anthropic-version` header.
ANTHROPIC_VERSION = "2026-10-21"
OPENAI_BASE_URL = "https://api.openai.com/v1"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

PROVIDERS: Final = ("anthropic", "openai", "gemini", "openai_compatible")

# Provider messages are shown in a Step's error. Long echoes (a provider can repeat the prompt)
# are cut, and the redactor scrubs any key that appears in them.
_MESSAGE_LIMIT: Final = 500

# Gemini finish reasons that mean the answer was withheld, not that it ran out of room.
_GEMINI_REFUSAL_REASONS: Final = frozenset(
    {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}
)


@dataclass(frozen=True)
class AiRequest:
    """The provider-independent part of a request, as the Node validated it."""

    model: str
    prompt: str
    system: str | None
    max_tokens: int
    effort: str | None
    output_schema: dict[str, Any] | None


@dataclass(frozen=True)
class ProviderRequest:
    url: str
    headers: dict[str, str]
    body: dict[str, Any]


@dataclass(frozen=True)
class AiAnswer:
    """A provider's answer. `stop_reason` is normalised: end, max_tokens, refusal or other."""

    text: str
    stop_reason: str
    raw_stop_reason: str | None
    refusal_reason: str | None
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class AiFailure:
    """A classified failure. `retryable` and `retry_after_s` feed the engine's retry rules."""

    error_class: str
    message: str
    retryable: bool
    retry_after_s: float | None = None


def base_url_for(provider: str, custom: str | None) -> str:
    """The API root for a provider, without a trailing slash. Only openai_compatible has a
    custom one (its Credential's base_url); the others read the module constants."""
    if provider == "anthropic":
        return ANTHROPIC_BASE_URL.rstrip("/")
    if provider == "openai":
        return OPENAI_BASE_URL.rstrip("/")
    if provider == "gemini":
        return GEMINI_BASE_URL.rstrip("/")
    return (custom or "").rstrip("/")


def build_request(
    provider: str, request: AiRequest, *, api_key: str | None, base_url: str
) -> ProviderRequest:
    """The HTTP request for `provider`. `api_key` is None when there is none to send (only a
    compatible server can have none)."""
    if provider == "anthropic":
        return _anthropic_request(request, api_key or "", base_url)
    if provider == "gemini":
        return _gemini_request(request, api_key or "", base_url)
    return _chat_request(provider, request, api_key, base_url)


# ---- requests ---------------------------------------------------------------------------------


def _anthropic_request(request: AiRequest, api_key: str, base_url: str) -> ProviderRequest:
    body: dict[str, Any] = {
        "model": request.model,
        "max_tokens": request.max_tokens,
        "messages": [{"role": "user", "content": request.prompt}],
    }
    if request.system is not None:
        body["system"] = request.system
    # One output_config carries both the depth (effort) and the schema.
    output_config: dict[str, Any] = {}
    if request.effort is not None:
        output_config["effort"] = request.effort
    if request.output_schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": request.output_schema}
    if output_config:
        body["output_config"] = output_config
    headers = {
        "x-api-key": api_key,
        "anthropic-version": ANTHROPIC_VERSION,
        "Content-Type": "application/json",
    }
    return ProviderRequest(f"{base_url}/v1/messages", headers, body)


def _chat_request(
    provider: str, request: AiRequest, api_key: str | None, base_url: str
) -> ProviderRequest:
    messages: list[dict[str, str]] = []
    if request.system is not None:
        messages.append({"role": "system", "content": request.system})
    messages.append({"role": "user", "content": request.prompt})
    body: dict[str, Any] = {"model": request.model, "messages": messages}
    if provider == "openai":
        body["max_completion_tokens"] = request.max_tokens
        if request.effort is not None:
            body["reasoning_effort"] = request.effort
    else:
        # openai_compatible servers implement the older parameter name, and take no effort.
        body["max_tokens"] = request.max_tokens
    if request.output_schema is not None:
        # Strict mode is OpenAI's own. Many compatible servers reject or ignore the flag.
        json_schema: dict[str, Any] = {"name": "output", "schema": request.output_schema}
        if provider == "openai":
            json_schema["strict"] = True
        body["response_format"] = {"type": "json_schema", "json_schema": json_schema}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return ProviderRequest(f"{base_url}/chat/completions", headers, body)


def _gemini_request(request: AiRequest, api_key: str, base_url: str) -> ProviderRequest:
    # The model is a path segment. A `models/` prefix is accepted, and the name is quoted so
    # nothing in it can change the path.
    name = quote(request.model.removeprefix("models/"), safe="")
    generation: dict[str, Any] = {"maxOutputTokens": request.max_tokens}
    if request.output_schema is not None:
        generation["responseMimeType"] = "application/json"
        generation["responseJsonSchema"] = request.output_schema
    if request.effort is not None:
        generation["thinkingConfig"] = {"thinkingLevel": request.effort}
    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": request.prompt}]}],
        "generationConfig": generation,
    }
    if request.system is not None:
        body["systemInstruction"] = {"parts": [{"text": request.system}]}
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    return ProviderRequest(f"{base_url}/models/{name}:generateContent", headers, body)


# ---- answers ----------------------------------------------------------------------------------


def parse_response(
    provider: str, status: int, headers: Mapping[str, str], body: bytes
) -> AiAnswer | AiFailure:
    """Classify one provider answer. `headers` are lowercased, as the client returns them."""
    data = _json_object(body)
    if not 200 <= status < 300:
        return _failure(provider, status, headers, data)
    if data is None:
        return AiFailure("ai_bad_response", "the provider's answer is not a JSON object", False)
    if provider == "anthropic":
        return _anthropic_answer(data)
    if provider == "gemini":
        return _gemini_answer(data)
    return _chat_answer(data)


def _anthropic_answer(data: dict[str, Any]) -> AiAnswer:
    blocks = _list(data.get("content"))
    # Only text blocks carry the answer. Thinking blocks are not returned as text.
    texts: list[str] = []
    for raw_block in blocks:
        block = _obj(raw_block)
        block_text = _str(block.get("text"))
        if block.get("type") == "text" and block_text is not None:
            texts.append(block_text)
    text = "".join(texts)
    raw = _str(data.get("stop_reason"))
    stop = {
        "end_turn": "end",
        "stop_sequence": "end",
        "max_tokens": "max_tokens",
        "refusal": "refusal",
    }
    normalised = stop.get(raw or "", "other")
    refusal_reason = _str(_obj(data.get("stop_details")).get("category"))
    usage = _obj(data.get("usage"))
    return AiAnswer(
        text=text,
        stop_reason=normalised,
        raw_stop_reason=raw,
        refusal_reason=refusal_reason if normalised == "refusal" else None,
        input_tokens=_int(usage.get("input_tokens")),
        output_tokens=_int(usage.get("output_tokens")),
    )


def _chat_answer(data: dict[str, Any]) -> AiAnswer | AiFailure:
    choices = _list(data.get("choices"))
    if not choices:
        return AiFailure("ai_bad_response", "the provider returned no choices", False)
    choice = _obj(choices[0])
    message = _obj(choice.get("message"))
    usage = _obj(data.get("usage"))
    raw = _str(choice.get("finish_reason"))
    text = _str(message.get("content")) or ""
    refusal = _str(message.get("refusal"))
    if refusal:
        stop, reason = "refusal", refusal[:_MESSAGE_LIMIT]
    elif raw == "content_filter":
        stop, reason = "refusal", "content_filter"
    else:
        stop = {"stop": "end", "length": "max_tokens"}.get(raw or "", "other")
        reason = None
    return AiAnswer(
        text=text,
        stop_reason=stop,
        raw_stop_reason=raw,
        refusal_reason=reason,
        input_tokens=_int(usage.get("prompt_tokens")),
        output_tokens=_int(usage.get("completion_tokens")),
    )


def _gemini_answer(data: dict[str, Any]) -> AiAnswer | AiFailure:
    usage = _obj(data.get("usageMetadata"))
    candidates = _list(data.get("candidates"))
    if not candidates:
        # No candidate at all: the prompt itself was blocked.
        block = _str(_obj(data.get("promptFeedback")).get("blockReason"))
        if block is not None:
            return AiAnswer(
                text="",
                stop_reason="refusal",
                raw_stop_reason=None,
                refusal_reason=block,
                input_tokens=_int(usage.get("promptTokenCount")),
                output_tokens=_int(usage.get("candidatesTokenCount")),
            )
        return AiFailure("ai_bad_response", "the provider returned no candidates", False)
    candidate = _obj(candidates[0])
    parts = _list(_obj(candidate.get("content")).get("parts"))
    texts: list[str] = []
    for raw_part in parts:
        part = _obj(raw_part)
        text = _str(part.get("text"))
        if text is not None and part.get("thought") is not True:
            texts.append(text)
    raw = _str(candidate.get("finishReason"))
    if raw == "STOP":
        stop = "end"
    elif raw == "MAX_TOKENS":
        stop = "max_tokens"
    elif raw in _GEMINI_REFUSAL_REASONS:
        stop = "refusal"
    else:
        stop = "other"
    return AiAnswer(
        text="".join(texts),
        stop_reason=stop,
        raw_stop_reason=raw,
        refusal_reason=raw if stop == "refusal" else None,
        input_tokens=_int(usage.get("promptTokenCount")),
        output_tokens=_int(usage.get("candidatesTokenCount")),
    )


# ---- errors -----------------------------------------------------------------------------------


def _gemini_bad_key(error: dict[str, Any]) -> bool:
    """Gemini answers a wrong or expired key with HTTP 400 and names the reason in
    error.details (google.rpc.ErrorInfo), so the status alone reads as a bad request."""
    return any(
        _str(_obj(detail).get("reason")) in ("API_KEY_INVALID", "API_KEY_EXPIRED")
        for detail in _list(error.get("details"))
    )


def _failure(
    provider: str, status: int, headers: Mapping[str, str], data: dict[str, Any] | None
) -> AiFailure:
    error = _obj(data.get("error")) if data is not None else {}
    message = _str(error.get("message")) or f"HTTP {status} from the provider"
    message = message[:_MESSAGE_LIMIT]
    # OpenAI names its quota error in `code`, and sometimes only in `type`.
    code = _str(error.get("code")) or _str(error.get("type")) or ""
    retry_after = parse_retry_after(headers.get("retry-after"))

    if status in (401, 403) or (provider == "gemini" and _gemini_bad_key(error)):
        return AiFailure("ai_unauthorized", message, False)
    if status == 404:
        return AiFailure("ai_model_not_found", message, False)
    if status == 400:
        return AiFailure("ai_bad_request", message, False)
    if status == 429:
        if provider == "openai" and code == "insufficient_quota":
            return AiFailure("ai_quota_exhausted", message, False)
        return AiFailure("ai_rate_limited", message, True, retry_after)
    if status == 529:
        return AiFailure("ai_overloaded", message, True, retry_after)
    retryable = http_status_retryable(status)
    return AiFailure(
        f"ai_http_{status}",
        message,
        retryable,
        retry_after if retryable else None,
    )


# ---- helpers ----------------------------------------------------------------------------------


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _json_object(raw: bytes) -> dict[str, Any] | None:
    try:
        value: Any = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except ValueError:
        return None
    return _obj(value) if isinstance(value, dict) else None


def _obj(value: Any) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _list(value: Any) -> list[Any]:
    return cast("list[Any]", value) if isinstance(value, list) else []


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value
