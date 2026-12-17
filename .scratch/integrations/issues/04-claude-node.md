# 04: Claude Node (AI step)

**What to build:** Authors add an AI step that sends a prompt to Claude and passes the answer (text, or JSON matching a schema) to later Nodes.

**Blocked by:** none

**Status:** ready-for-agent

## Context

- Endpoint: `POST https://api.anthropic.com/v1/messages`, headers `x-api-key`, `anthropic-version`, `content-type: application/json`.
- The request must go through `ctx.http`, because Nodes never open sockets (SSRF guard, redaction, tracing). So the Node builds the request itself instead of using the `anthropic` SDK. Record this choice in the hand-off report so it can become an ADR. Check the current API reference for the `anthropic-version` value, the request shape and the response shape before writing code, rather than relying on memory.
- Default model `claude-opus-5-5`. Thinking is always on for that model; depth is set with `output_config.effort` (`low` … `max`, default `medium`). Do not send `thinking: {type: "disabled"}`, `budget_tokens`, `temperature`, `top_p` or `top_k`: the current models reject them with a 400.
- JSON output uses structured outputs: `output_config: {format: {type: "json_schema", schema: ...}}` (check the exact shape in the docs).
- Always check `stop_reason` before reading `content`. `refusal` (with `stop_details.category`) and `max_tokens` are outcomes the Node must report, not crash on.

## Acceptance criteria

- [ ] An `anthropic` Credential kind stores `{api_key}`, secret, redacted. (A `header` Credential with `x-api-key` would also work, but a named kind gives a clear label in the form and a kind check in the Node.)
- [ ] A `claude` Node type (version 1) with config: `credential_id`; `model` (string, default `claude-opus-5-5`); `system` (optional template); `prompt` (template, required); `max_tokens` (int, default 16 000, max 64 000); `effort` (`low` | `medium` | `high` | `xhigh` | `max`, optional); `output_schema` (optional JSON Schema object; when set the response is constrained to it).
- [ ] Output: `{"text": <joined text blocks>, "json": <parsed object when output_schema was set>, "model", "stop_reason", "usage": {"input_tokens", "output_tokens"}}`.
- [ ] `stop_reason: "refusal"` fails the Step as fatal `claude_refused` with the category. `max_tokens` fails as fatal `claude_truncated` (raise `max_tokens`). When `output_schema` is set and the text does not parse as JSON, fail fatal `claude_invalid_json`.
- [ ] Error handling: 429 and 529 (overloaded) are retryable and honour `retry-after`. 500/502/503 retryable. 400 fatal with the API's `error.message`. 401/403 fatal `claude_unauthorized`. Timeout is long (at least 300 s) because answers can take minutes; transport errors via `domain/retries.py`.
- [ ] The answer is recorded with `ctx.side_effect`, so a retry after a crash past the response, or a Replay, returns the recorded answer instead of paying for a second, different one.
- [ ] Pacing per Workspace, keyed by credential, default 50 requests a minute.
- [ ] The API base URL is a module constant that tests override; tests use a scripted server, never the real API. Cover: text answer, schema answer, invalid JSON, refusal, `max_tokens`, 429 with retry-after, 529, 400, Replay returns the recorded answer, API key redacted.
- [ ] The node appears in the picker with a label and icon; `prompt` and `system` use the template widget, `output_schema` a JSON editor.
- [ ] All checks in `spec.md` pass.

## Out of scope

Tool use, streaming to the UI, images and files, multi-turn conversations.
