"""AI Node (ticket 04, spec "Node types", "Secrets" and "Outbound integrations").

One Node type for four providers: Anthropic, OpenAI, Gemini and any OpenAI-compatible server. The
provider is the kind of the Credential the Node names, so there is no separate provider field and
no mismatch to check. The kind picks the adapter in domain/ai_providers.py, which builds the request
and reads the answer. A Credential of any other kind is refused (credential_kind_mismatch). This
module does what is shared: the Credential, the request through ctx.http, the pacing, and the
Step's output or failure.

The answer is recorded under the Lineage key (ctx.side_effect) as soon as the provider returns it,
whatever it says. A retry after a crash past the answer, or a Replay, returns the recorded answer
and pays for no second, different one. The output is derived from the recorded answer each time,
so a refusal or a truncation fails the same way on a Replay. A failure with no answer (a 429, a
500, a transport error) is not recorded, so the next Attempt asks again.

With `output_schema`, the provider's native schema mode is requested, and the text is also parsed
as JSON and, when the schema's top-level type is object, checked to be an object. This is not a
full JSON Schema validation: the project has no schema validator, so the `required`, `enum` and
nested rules are trusted to the provider's schema mode.

Only the Credential's base_url can change where a request goes. A Template cannot pick it, because
the Node reads it from the Credential.
"""

import dataclasses
import json
import uuid
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field, field_validator

from autoworkflows.domain.ai_providers import (
    PROVIDERS,
    AiAnswer,
    AiFailure,
    AiRequest,
    base_url_for,
    build_request,
    parse_response,
)
from autoworkflows.domain.credentials import SecretError, parse_secret
from autoworkflows.domain.retries import transport_error_retryable
from autoworkflows.nodes.sdk import (
    Complete,
    CredentialUnreadable,
    Fail,
    MissingCredential,
    NodeResult,
    NodeType,
    OutboundBlocked,
    OutboundTransportError,
    StepContext,
    credential_field,
    template_field,
)

KIND = "ai"
# A model can think for minutes. The Step keeps its lease alive while it waits (engine/heartbeat).
TIMEOUT_S = 300.0
# A schema is sent to the provider in every request. Larger ones are refused here.
MAX_SCHEMA_CHARS = 20_000
MAX_OUTPUT_TOKENS = 64_000

Effort = Literal["low", "medium", "high"]


class AiConfig(BaseModel):
    # The Credential's kind names the provider (anthropic, openai, gemini or openai_compatible).
    credential_id: uuid.UUID = credential_field(PROVIDERS, default=...)
    # Literal, not a Template: the model name is part of the request, not data a run supplies.
    model: str = Field(
        min_length=1,
        max_length=200,
        description=(
            "The model id. Examples: claude-opus-5-5 (Anthropic), gpt-5 (OpenAI), "
            "gemini-3-pro-preview (Gemini), llama3.1 (Ollama)."
        ),
    )
    system: str | None = template_field(default=None, min_length=1, max_length=20_000)
    prompt: str = template_field(min_length=1, max_length=100_000)
    max_tokens: int = Field(default=4096, ge=1, le=MAX_OUTPUT_TOKENS)
    effort: Effort | None = None
    # A JSON Schema object. Typed Any so the editor shows a JSON box for it.
    output_schema: Any = Field(default=None, json_schema_extra={"label": "Output JSON schema"})

    @field_validator("output_schema")
    @classmethod
    def _schema_is_an_object(cls, value: Any) -> Any:
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("output_schema must be a JSON object")
        if len(json.dumps(value, allow_nan=False)) > MAX_SCHEMA_CHARS:
            raise ValueError("output_schema is too large")
        return value


class AiNode(NodeType):
    type: ClassVar[str] = "ai"
    version: ClassVar[int] = 1
    Config = AiConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    literal_fields: ClassVar[tuple[str, ...]] = ("/credential_id", "/model")
    credential_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)

    # Pacing per Workspace and Credential: 50 requests a minute to one key.
    rate_limit: ClassVar[tuple[int, float] | None] = (50, 60.0)

    @classmethod
    def rate_limit_key(cls, config: BaseModel) -> str | None:
        assert isinstance(config, AiConfig)
        return str(config.credential_id)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, AiConfig)
        try:
            credential = await ctx.credentials.get(config.credential_id)
        except MissingCredential:
            return Fail("missing_credential", "the credential does not exist in this workspace")
        except CredentialUnreadable:
            return Fail("credential_unreadable", "the credential could not be decrypted")
        # The kind is the provider. Any other kind is a Credential for a different Node type.
        if credential.kind not in PROVIDERS:
            return Fail(
                "credential_kind_mismatch",
                f"a {credential.kind} credential cannot be used by an AI Node",
                retryable=False,
            )
        provider = credential.kind
        try:
            secret = parse_secret(credential.kind, credential.secret)
        except SecretError:
            return Fail("credential_unreadable", "the credential has an unexpected shape")

        api_key = secret.get("api_key") or None
        base_url = base_url_for(provider, secret.get("base_url"))
        request = build_request(
            provider,
            AiRequest(
                model=config.model,
                prompt=config.prompt,
                system=config.system,
                max_tokens=config.max_tokens,
                effort=config.effort,
                output_schema=config.output_schema,
            ),
            api_key=api_key,
            base_url=base_url,
        )

        record = await ctx.side_effect.begin(ctx.idempotency_key, KIND)
        if record.done:
            answer = AiAnswer(**record.result)
        else:
            try:
                response = await ctx.http.request(
                    "POST",
                    request.url,
                    headers=request.headers,
                    content=json.dumps(request.body, allow_nan=False).encode("utf-8"),
                    timeout_s=TIMEOUT_S,
                )
            except OutboundBlocked as exc:
                return Fail(exc.code, exc.message, retryable=False)
            except OutboundTransportError as exc:
                return Fail(exc.kind, exc.message, retryable=transport_error_retryable(exc.kind))

            parsed = parse_response(provider, response.status, response.headers, response.body)
            if isinstance(parsed, AiFailure):
                return Fail(
                    parsed.error_class,
                    parsed.message,
                    retryable=parsed.retryable,
                    retry_after_s=parsed.retry_after_s,
                )
            answer = parsed
            await ctx.side_effect.finish(ctx.idempotency_key, dataclasses.asdict(answer))

        return _step_result(provider, config, answer)


def _step_result(provider: str, config: AiConfig, answer: AiAnswer) -> NodeResult:
    """The Step's outcome for a recorded answer: a refusal or a truncation fails, and a schema
    answer must parse as JSON."""
    if answer.stop_reason == "refusal":
        reason = f" ({answer.refusal_reason})" if answer.refusal_reason else ""
        return Fail("ai_refused", f"the model refused to answer{reason}", retryable=False)
    if answer.stop_reason == "max_tokens":
        return Fail(
            "ai_truncated",
            "the answer was cut off at max_tokens; raise max_tokens",
            retryable=False,
        )
    output: dict[str, Any] = {
        "provider": provider,
        "model": config.model,
        "text": answer.text,
        "stop_reason": answer.stop_reason,
        "raw_stop_reason": answer.raw_stop_reason,
        "usage": {"input_tokens": answer.input_tokens, "output_tokens": answer.output_tokens},
    }
    if config.output_schema is not None:
        try:
            value = json.loads(answer.text, parse_constant=_reject_constant)
        except ValueError:
            return Fail("ai_invalid_json", "the answer is not valid JSON", retryable=False)
        if config.output_schema.get("type") == "object" and not isinstance(value, dict):
            return Fail("ai_invalid_json", "the answer is JSON but not an object", retryable=False)
        output["json"] = value
    return Complete(output=output)


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")
