"""The AI Node's provider adapters, on fixture dicts (ticket 04). Pure: no network, no database.

Each provider has a request shape and an answer shape. The fixtures are the bodies the provider
documents, trimmed to the fields the adapter reads. The Node tests (tests/nodes/test_ai.py) run
the same adapters through the API against a scripted server.
"""

import json
from typing import Any

import pytest

from autoworkflows.domain import ai_providers
from autoworkflows.domain.ai_providers import (
    AiAnswer,
    AiFailure,
    AiRequest,
    base_url_for,
    build_request,
    parse_response,
)

KEY = "key-VALUE-123456"
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"name": {"type": "string"}},
    "required": ["name"],
}


def _request(**overrides: Any) -> AiRequest:
    values: dict[str, Any] = {
        "model": "model-x",
        "prompt": "Say hi to Ada",
        "system": None,
        "max_tokens": 512,
        "effort": None,
        "output_schema": None,
    }
    values.update(overrides)
    return AiRequest(**values)


def _json(value: Any) -> bytes:
    return json.dumps(value).encode()


# ---- Anthropic --------------------------------------------------------------------------------


def test_anthropic_request_uses_the_messages_endpoint_and_version_header() -> None:
    built = build_request(
        "anthropic", _request(system="Be brief"), api_key=KEY, base_url="https://api.test"
    )

    assert built.url == "https://api.test/v1/messages"
    assert built.headers["x-api-key"] == KEY
    assert built.headers["anthropic-version"] == ai_providers.ANTHROPIC_VERSION
    assert built.body == {
        "model": "model-x",
        "max_tokens": 512,
        "system": "Be brief",
        "messages": [{"role": "user", "content": "Say hi to Ada"}],
    }


def test_anthropic_never_sends_sampling_or_thinking_controls() -> None:
    built = build_request(
        "anthropic", _request(effort="high", output_schema=SCHEMA), api_key=KEY, base_url="x"
    )

    for banned in ("temperature", "top_p", "top_k", "thinking"):
        assert banned not in built.body


def test_anthropic_merges_effort_and_schema_into_one_output_config() -> None:
    built = build_request(
        "anthropic",
        _request(effort="medium", output_schema=SCHEMA),
        api_key=KEY,
        base_url="x",
    )

    assert built.body["output_config"] == {
        "effort": "medium",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }


def test_anthropic_text_answer_joins_only_text_blocks() -> None:
    body = _json(
        {
            "content": [
                {"type": "thinking", "thinking": "hmm"},
                {"type": "text", "text": "Hello "},
                {"type": "text", "text": "Ada"},
            ],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 12, "output_tokens": 4},
        }
    )

    answer = parse_response("anthropic", 200, {}, body)

    assert answer == AiAnswer(
        text="Hello Ada",
        stop_reason="end",
        raw_stop_reason="end_turn",
        refusal_reason=None,
        input_tokens=12,
        output_tokens=4,
    )


def test_anthropic_refusal_carries_the_category() -> None:
    body = _json(
        {
            "content": [],
            "stop_reason": "refusal",
            "stop_details": {"category": "cyber"},
            "usage": {"input_tokens": 3, "output_tokens": 0},
        }
    )

    answer = parse_response("anthropic", 200, {}, body)

    assert isinstance(answer, AiAnswer)
    assert answer.stop_reason == "refusal"
    assert answer.refusal_reason == "cyber"


def test_anthropic_truncation_is_max_tokens() -> None:
    body = _json({"content": [{"type": "text", "text": "Hel"}], "stop_reason": "max_tokens"})

    answer = parse_response("anthropic", 200, {}, body)

    assert isinstance(answer, AiAnswer)
    assert answer.stop_reason == "max_tokens"


@pytest.mark.parametrize(
    ("status", "error_type", "error_class", "retryable"),
    [
        (400, "invalid_request_error", "ai_bad_request", False),
        (401, "authentication_error", "ai_unauthorized", False),
        (403, "permission_error", "ai_unauthorized", False),
        (404, "not_found_error", "ai_model_not_found", False),
        (429, "rate_limit_error", "ai_rate_limited", True),
        (529, "overloaded_error", "ai_overloaded", True),
        (500, "api_error", "ai_http_500", True),
        (413, "request_too_large", "ai_http_413", False),
    ],
)
def test_anthropic_errors_are_classified(
    status: int, error_type: str, error_class: str, retryable: bool
) -> None:
    body = _json({"type": "error", "error": {"type": error_type, "message": "nope"}})

    failure = parse_response("anthropic", status, {}, body)

    assert failure == AiFailure(error_class, "nope", retryable, None)


def test_a_retry_after_header_is_read_on_a_retryable_error() -> None:
    body = _json({"type": "error", "error": {"type": "rate_limit_error", "message": "slow"}})

    failure = parse_response("anthropic", 429, {"retry-after": "42"}, body)

    assert failure == AiFailure("ai_rate_limited", "slow", True, 42.0)


# ---- OpenAI and openai_compatible -------------------------------------------------------------


def test_openai_request_uses_max_completion_tokens_reasoning_and_strict_schema() -> None:
    built = build_request(
        "openai",
        _request(system="Be brief", effort="low", output_schema=SCHEMA),
        api_key=KEY,
        base_url="https://api.test/v1",
    )

    assert built.url == "https://api.test/v1/chat/completions"
    assert built.headers["Authorization"] == f"Bearer {KEY}"
    assert built.body == {
        "model": "model-x",
        "messages": [
            {"role": "system", "content": "Be brief"},
            {"role": "user", "content": "Say hi to Ada"},
        ],
        "max_completion_tokens": 512,
        "reasoning_effort": "low",
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "output", "schema": SCHEMA, "strict": True},
        },
    }


def test_openai_compatible_uses_max_tokens_and_no_effort() -> None:
    built = build_request(
        "openai_compatible",
        _request(effort="high"),
        api_key=KEY,
        base_url="http://localhost:11434/v1",
    )

    assert built.url == "http://localhost:11434/v1/chat/completions"
    assert built.body["max_tokens"] == 512
    assert "max_completion_tokens" not in built.body
    assert "reasoning_effort" not in built.body


def test_openai_compatible_without_a_key_sends_no_authorization_header() -> None:
    built = build_request(
        "openai_compatible", _request(), api_key=None, base_url="http://127.0.0.1:1/v1"
    )

    assert "Authorization" not in built.headers


def test_openai_compatible_schema_is_sent_without_the_strict_flag() -> None:
    built = build_request(
        "openai_compatible",
        _request(output_schema=SCHEMA),
        api_key=None,
        base_url="http://127.0.0.1:1/v1",
    )

    assert built.body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "output", "schema": SCHEMA},
    }


def test_openai_text_answer_reads_the_first_choice() -> None:
    body = _json(
        {
            "choices": [
                {"message": {"role": "assistant", "content": "Hi Ada"}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }
    )

    answer = parse_response("openai", 200, {}, body)

    assert answer == AiAnswer(
        text="Hi Ada",
        stop_reason="end",
        raw_stop_reason="stop",
        refusal_reason=None,
        input_tokens=10,
        output_tokens=5,
    )


def test_openai_refusal_field_is_a_refusal() -> None:
    body = _json(
        {
            "choices": [
                {
                    "message": {"content": None, "refusal": "I can't help with that."},
                    "finish_reason": "stop",
                }
            ],
        }
    )

    answer = parse_response("openai", 200, {}, body)

    assert isinstance(answer, AiAnswer)
    assert answer.stop_reason == "refusal"
    assert answer.refusal_reason == "I can't help with that."


def test_openai_length_is_truncation_and_content_filter_is_a_refusal() -> None:
    length = _json({"choices": [{"message": {"content": "x"}, "finish_reason": "length"}]})
    filtered = _json(
        {"choices": [{"message": {"content": None}, "finish_reason": "content_filter"}]}
    )

    truncated = parse_response("openai", 200, {}, length)
    blocked = parse_response("openai", 200, {}, filtered)

    assert isinstance(truncated, AiAnswer)
    assert truncated.stop_reason == "max_tokens"
    assert isinstance(blocked, AiAnswer)
    assert blocked.stop_reason == "refusal"
    assert blocked.refusal_reason == "content_filter"


def test_openai_quota_exhaustion_is_fatal_not_a_rate_limit() -> None:
    body = _json(
        {
            "error": {
                "message": "You exceeded your quota.",
                "type": "insufficient_quota",
                "code": "insufficient_quota",
            }
        }
    )

    failure = parse_response("openai", 429, {}, body)

    assert failure == AiFailure("ai_quota_exhausted", "You exceeded your quota.", False, None)


def test_a_429_without_the_quota_code_is_retryable_for_openai() -> None:
    body = _json({"error": {"message": "Too many requests", "type": "requests", "code": None}})

    failure = parse_response("openai", 429, {"retry-after": "5"}, body)

    assert failure == AiFailure("ai_rate_limited", "Too many requests", True, 5.0)


def test_openai_compatible_429_insufficient_quota_is_not_special() -> None:
    body = _json({"error": {"message": "quota", "code": "insufficient_quota"}})

    failure = parse_response("openai_compatible", 429, {}, body)

    assert failure == AiFailure("ai_rate_limited", "quota", True, None)


@pytest.mark.parametrize(
    ("status", "error_class", "retryable"),
    [
        (400, "ai_bad_request", False),
        (401, "ai_unauthorized", False),
        (404, "ai_model_not_found", False),
        (503, "ai_http_503", True),
    ],
)
def test_openai_errors_are_classified(status: int, error_class: str, retryable: bool) -> None:
    body = _json({"error": {"message": "bad", "type": "x", "code": "y"}})

    failure = parse_response("openai", status, {}, body)

    assert failure == AiFailure(error_class, "bad", retryable, None)


def test_an_answer_without_choices_is_a_bad_response() -> None:
    failure = parse_response("openai", 200, {}, _json({"choices": []}))

    assert failure == AiFailure("ai_bad_response", "the provider returned no choices", False)


# ---- Gemini -----------------------------------------------------------------------------------


def test_gemini_request_uses_the_key_header_and_the_model_path() -> None:
    built = build_request(
        "gemini",
        _request(system="Be brief", max_tokens=700),
        api_key=KEY,
        base_url="https://gemini.test/v1beta",
    )

    assert built.url == "https://gemini.test/v1beta/models/model-x:generateContent"
    assert built.headers["x-goog-api-key"] == KEY
    assert "Authorization" not in built.headers
    assert built.body == {
        "contents": [{"role": "user", "parts": [{"text": "Say hi to Ada"}]}],
        "systemInstruction": {"parts": [{"text": "Be brief"}]},
        "generationConfig": {"maxOutputTokens": 700},
    }


def test_gemini_schema_and_effort_go_in_generation_config() -> None:
    built = build_request(
        "gemini",
        _request(effort="high", output_schema=SCHEMA),
        api_key=KEY,
        base_url="https://gemini.test/v1beta",
    )

    assert built.body["generationConfig"] == {
        "maxOutputTokens": 512,
        "responseMimeType": "application/json",
        "responseJsonSchema": SCHEMA,
        "thinkingConfig": {"thinkingLevel": "high"},
    }


def test_gemini_model_name_is_quoted_so_it_cannot_change_the_path() -> None:
    built = build_request(
        "gemini", _request(model="models/a?b/../c"), api_key=KEY, base_url="https://g.test"
    )

    assert built.url == "https://g.test/models/a%3Fb%2F..%2Fc:generateContent"


def test_gemini_text_answer_skips_thought_parts() -> None:
    body = _json(
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"text": "private", "thought": True},
                            {"text": "Hello "},
                            {"text": "Ada"},
                        ]
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 3},
        }
    )

    answer = parse_response("gemini", 200, {}, body)

    assert answer == AiAnswer(
        text="Hello Ada",
        stop_reason="end",
        raw_stop_reason="STOP",
        refusal_reason=None,
        input_tokens=8,
        output_tokens=3,
    )


def test_gemini_safety_finish_is_a_refusal() -> None:
    body = _json({"candidates": [{"content": {"parts": []}, "finishReason": "SAFETY"}]})

    answer = parse_response("gemini", 200, {}, body)

    assert isinstance(answer, AiAnswer)
    assert answer.stop_reason == "refusal"
    assert answer.refusal_reason == "SAFETY"


def test_gemini_blocked_prompt_is_a_refusal_with_the_block_reason() -> None:
    body = _json({"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}})

    answer = parse_response("gemini", 200, {}, body)

    assert isinstance(answer, AiAnswer)
    assert answer.stop_reason == "refusal"
    assert answer.refusal_reason == "PROHIBITED_CONTENT"


def test_gemini_max_tokens_is_truncation() -> None:
    body = _json(
        {"candidates": [{"content": {"parts": [{"text": "x"}]}, "finishReason": "MAX_TOKENS"}]}
    )

    answer = parse_response("gemini", 200, {}, body)

    assert isinstance(answer, AiAnswer)
    assert answer.stop_reason == "max_tokens"


def test_gemini_errors_are_classified_and_the_message_is_kept() -> None:
    body = _json({"error": {"code": 400, "message": "Unknown name", "status": "INVALID_ARGUMENT"}})

    failure = parse_response("gemini", 400, {}, body)

    assert failure == AiFailure("ai_bad_request", "Unknown name", False, None)


def test_a_bad_gemini_key_is_unauthorized_although_gemini_answers_400() -> None:
    # Gemini's own reply to a wrong key: HTTP 400, with the reason in error.details.
    body = _json(
        {
            "error": {
                "code": 400,
                "message": "API key not valid. Please pass a valid API key.",
                "status": "INVALID_ARGUMENT",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                        "reason": "API_KEY_INVALID",
                        "domain": "googleapis.com",
                    }
                ],
            }
        }
    )

    failure = parse_response("gemini", 400, {}, body)

    assert failure == AiFailure(
        "ai_unauthorized", "API key not valid. Please pass a valid API key.", False, None
    )


def test_a_long_provider_message_is_cut() -> None:
    body = _json({"error": {"message": "x" * 5000}})

    failure = parse_response("gemini", 400, {}, body)

    assert isinstance(failure, AiFailure)
    assert len(failure.message) == 500


def test_a_non_json_answer_is_a_bad_response() -> None:
    failure = parse_response("gemini", 200, {}, b"<html>oops</html>")

    assert failure == AiFailure(
        "ai_bad_response", "the provider's answer is not a JSON object", False
    )


# ---- base URLs --------------------------------------------------------------------------------


def test_base_urls_are_read_from_the_module_constants_at_call_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ai_providers, "OPENAI_BASE_URL", "http://scripted.test/v1/")

    assert base_url_for("openai", None) == "http://scripted.test/v1"


def test_the_compatible_base_url_comes_from_the_credential_without_a_trailing_slash() -> None:
    assert (
        base_url_for("openai_compatible", "http://127.0.0.1:11434/v1/")
        == "http://127.0.0.1:11434/v1"
    )
