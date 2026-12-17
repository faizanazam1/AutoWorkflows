# 03: Telegram Node

**What to build:** Authors send a Telegram message from a bot, without exposing the bot token.

**Blocked by:** none

**Status:** ready-for-agent

Follow `nodes/discord.py` and `tests/nodes/test_discord.py`.

## Context

The Bot API puts the token in the URL path: `POST https://api.telegram.org/bot<token>/sendMessage`. No existing Credential kind fits: `bearer` sends a header and `query` a parameter. The token must never reach a URL that is logged or stored, so redaction matters more here than for header-based kinds.

## Acceptance criteria

- [ ] A `telegram_bot` Credential kind stores `{token}`. Validation: the shape `<digits>:<35+ chars of [A-Za-z0-9_-]>`.
- [ ] `secret_values` returns the token, and the redactor scrubs it from any URL that appears in an output, error, log line or trace span. A test asserts that a transport error (whose message may contain the URL) has the token removed.
- [ ] A `telegram` Node type (version 1) with config `credential_id` (kind `telegram_bot`), `chat_id` (template; a number or `@channelname`), `text` (template, 1–4096 chars), optional `parse_mode` (`MarkdownV2` | `HTML`), optional `disable_notification` (bool).
- [ ] The API base URL is a module constant that tests override (the same seam pattern as Discord); production stays `https://api.telegram.org`.
- [ ] Send through `ctx.http`, recorded with `ctx.side_effect`; a retry or Replay does not send twice.
- [ ] Response handling: Telegram answers JSON `{ok, result | error_code, description, parameters}`. `ok: true` completes with `{"message_id", "chat_id"}`. 429 is retryable with `parameters.retry_after` (falling back to `Retry-After`). 400 (bad chat id, parse error) and 403 (bot blocked or not in the chat) are fatal with `description` in the message. 401 is fatal (`telegram_unauthorized`). Others via `domain/retries.py`.
- [ ] Pacing per Workspace at 30 a minute, one bucket.
- [ ] Tests mirror the Discord tests, plus the redaction-in-URL test above.
- [ ] The node appears in the picker with a label and icon.
- [ ] All checks in `spec.md` pass.

## Out of scope

Receiving Telegram updates (a Trigger). The generic webhook Trigger with `setWebhook` and the `X-Telegram-Bot-Api-Secret-Token` header can be a later ticket.
