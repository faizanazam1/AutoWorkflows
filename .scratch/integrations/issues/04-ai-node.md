# 04: AI Node (Claude, OpenAI, Gemini, OpenAI-compatible)

**What to build:** Authors add an AI step that sends a prompt to a model from the provider they choose and pass the answer (text, or JSON matching a schema) to later Nodes. Switching provider changes one field, not the Workflow.

**Blocked by:** none

**Status:** resolved

## Context

One Node type with a `provider` field. Everything the engine guarantees is shared: credential-only secrets and redaction, `ctx.side_effect` (no second paid answer on retry or Replay), pacing, retries and the error contract. Only a small **provider adapter** differs per provider: it turns the shared config into an HTTP request and the provider's answer into the shared output or a classified failure.

The providers differ in four ways the adapters must absorb:

| | Anthropic | OpenAI | Gemini | OpenAI-compatible |
|---|---|---|---|---|
| Endpoint | `POST https://api.anthropic.com/v1/messages` | `POST https://api.openai.com/v1/chat/completions` | `POST https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent` | `POST {base_url}/chat/completions` |
| Auth | `x-api-key`, plus `anthropic-version` | `Authorization: Bearer` | `x-goog-api-key` | `Authorization: Bearer` when a key is set |
| JSON output | `output_config.format` (json_schema) | `response_format` (json_schema, strict) | `generationConfig.responseMimeType` + `responseSchema` | `response_format`, if the server supports it |
| Refusal | `stop_reason: "refusal"` (+ `stop_details.category`) | `message.refusal` set | `finishReason: SAFETY` or `promptFeedback.blockReason` | as OpenAI, when present |
| Truncation | `stop_reason: "max_tokens"` | `finish_reason: "length"` | `finishReason: MAX_TOKENS` | `finish_reason: "length"` |

The table is a starting point from memory. **Check each provider's current API reference before writing its adapter** (field names, the right max-tokens parameter, the API version header, the JSON-schema subset each one accepts), and correct this ticket in the hand-off report where it is wrong.

OpenAI and OpenAI-compatible share one adapter on Chat Completions, because that is the API compatible servers (Ollama, LM Studio, vLLM, Groq, Mistral, Gemini's own compatibility endpoint, …) implement. The OpenAI Responses API is out of scope.

All requests go through `ctx.http` (Nodes never open sockets), so the Node builds requests itself rather than using the providers' SDKs. Record this choice in the hand-off report so it can become an ADR.

Anthropic specifics: current models (default suggestion `claude-opus-5-5`) always think; depth is set with `output_config.effort`. Never send `thinking: {type: "disabled"}`, `budget_tokens`, `temperature`, `top_p` or `top_k`: current models reject them with a 400. Read the text from `content` blocks of type `text` only.

## Design

- **Adapters are pure.** Put them in the domain layer (for example `domain/ai_providers.py`): `build_request(provider, config, secret) -> (url, headers, body)` and `parse_response(provider, status, headers, body) -> AiAnswer | AiFailure`. No I/O, so each one is unit-tested on recorded request/response fixtures. `nodes/ai.py` does credentials, `ctx.side_effect`, `ctx.http` and turns `AiFailure` into `Fail`.
- **Adding a provider later** means one adapter, one Credential kind and fixtures; nothing in the Node or the engine changes. Keep the registry of adapters a simple dict keyed by provider.

## Acceptance criteria

Credentials
- [x] Credential kinds `anthropic` `{api_key}`, `openai` `{api_key}`, `gemini` `{api_key}` and `openai_compatible` `{base_url, api_key}` where `api_key` is optional (a local Ollama needs none). Keys are secret and redacted; an absent or short key is left out of `secret_values` as `smtp` does.
- [x] `base_url` must be `http` or `https`, with no query or fragment. It lives in the Credential, not the Node config, so a Template can never point it elsewhere. Requests to it still pass through `ctx.http`'s network policy; a test shows a `localhost` base URL works under the local-mode policy.
- [x] The Node refuses a Credential whose kind does not match `provider` (`credential_kind_mismatch`, fatal).

Node
- [x] An `ai` Node type (version 1). Config: `provider` (`anthropic` | `openai` | `gemini` | `openai_compatible`); `credential_id`; `model` (string, required; the editor suggests a default per provider); `system` (optional template); `prompt` (template, required); `max_tokens` (int, default 4096, max 64 000); `effort` (optional `low` | `medium` | `high`; mapped to Anthropic `output_config.effort`, OpenAI `reasoning_effort` and Gemini's thinking setting where the model supports it, never sent to `openai_compatible`); `output_schema` (optional JSON Schema object).
- [x] Output, the same for every provider: `{"provider", "model", "text", "json" (only when output_schema is set), "stop_reason" (normalised: "end" | "max_tokens" | "refusal" | "other"), "raw_stop_reason", "usage": {"input_tokens", "output_tokens"}}`.
- [x] With `output_schema`, the provider's native schema mode is used and the text is also parsed and checked against the schema in the Node. A provider or compatible server without schema support still gets a parse check. Failure is fatal `ai_invalid_json`.
- [x] Refusal fails the Step fatal `ai_refused` (with the provider's category or reason when given). Truncation fails fatal `ai_truncated`.

Errors and retries
- [x] Retryable: 429 (honouring `retry-after` where sent), Anthropic 529, any 500/502/503/504, transport errors via `domain/retries.py`. Exception: an OpenAI 429 whose error code is `insufficient_quota` is fatal `ai_quota_exhausted` (retrying cannot help).
- [x] Fatal: 400 (with the provider's error message), 401/403 `ai_unauthorized`, 404 `ai_model_not_found`.
- [x] Timeout at least 300 s; answers can take minutes.

Guarantees
- [x] The answer is recorded with `ctx.side_effect` under the Lineage key, so a retry after a crash past the response, or a Replay, returns the recorded answer instead of paying for a second, different one.
- [x] Pacing per Workspace keyed by Credential, default 50 requests a minute.
- [x] No key appears in any output, error, log line, Run event or trace span, including Gemini's when a provider error echoes the request.

Tests
- [x] Adapter unit tests per provider on fixtures: text answer, schema answer, refusal, truncation, each error class.
- [x] Node tests through the API against scripted servers (the base URLs are module constants that tests override; `openai_compatible` uses its Credential's `base_url`): one happy path per provider, kind mismatch, retry on 429 then success, Replay returns the recorded answer, redaction of each key kind.
- [x] No test calls a real provider.

Editor
- [x] The Node appears in the picker as "AI" with an icon. (Changed at review: there is no `provider` field; the provider is the selected Credential's kind, so no picker filtering is needed. `model` has help text with example ids per provider.) `prompt` and `system` use the template widget; `output_schema` a JSON editor.
- [x] All checks in `spec.md` pass.

## Out of scope

Tool or function calling, streaming to the UI, images and files, multi-turn conversations, the OpenAI Responses API, embeddings, cost accounting.

## Notes for the reviewer

This is the largest ticket in the effort. If it runs long, a clean split is: 04a the Node, the adapter seam, Anthropic and OpenAI-compatible; 04b OpenAI and Gemini adapters.

## Comments

- Pure adapters in `domain/ai_providers.py` (`build_request` / `parse_response` → `AiAnswer` | `AiFailure`); `nodes/ai.py` does credentials, `ctx.side_effect`, `ctx.http` and pacing (50/min per Credential). The answer is recorded as soon as the provider returns it, so a Replay re-derives the same output or failure without a second request.
- Review change: the `provider` config field was dropped; the provider is the Credential's kind. openai_compatible gets `response_format` json_schema without `strict`; OpenAI keeps `strict: true`.
- `ANTHROPIC_VERSION = "2026-10-21"`; Gemini uses `responseJsonSchema` and `thinkingConfig.thinkingLevel` (not verified against live Gemini docs, which now lead with the Interactions API). No JSON Schema validator dependency: the Node checks the answer parses as JSON and is an object when the schema's top-level type is object.
- ADR candidate: Nodes call provider APIs through `ctx.http`, not provider SDKs.
