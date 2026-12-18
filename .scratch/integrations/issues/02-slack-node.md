# 02: Slack Node

**What to build:** Authors post to a Slack channel through an incoming webhook, without exposing the webhook URL.

**Blocked by:** none

**Status:** resolved

Follow `nodes/discord.py` and `tests/nodes/test_discord.py` closely.

## Acceptance criteria

- [x] A `slack_webhook` Credential kind stores `{url}`. Validation accepts only `https://hooks.slack.com/services/<T…>/<B…>/<token>`. Like `DISCORD_WEBHOOK_ORIGINS`, the allowed origin is a module tuple that tests extend; production stays `https://hooks.slack.com`.
- [x] `secret_values` returns the URL and its last path segment (the token), so both are redacted.
- [x] A `slack` Node type (version 1) with config `credential_id` (kind `slack_webhook`), `text` (template, 1–40 000 chars) and optional `blocks` (template; when given, it must evaluate to a JSON array and is sent as Block Kit `blocks`).
- [x] The post goes through `ctx.http` and is recorded with `ctx.side_effect` under the Lineage key, so a retry or Replay does not post twice.
- [x] Response handling: 2xx is success (Slack answers `ok` as text; output `{"ok": true}`). 429 is retryable and honours `Retry-After`. 404 and 410 (webhook removed or channel archived) are fatal. 400 with a Slack error string (`invalid_payload`, `no_text`, …) is fatal and the string is in the error message. Other statuses go through `domain/retries.py`.
- [x] Posts are paced per Workspace at 60 a minute, one bucket for all Slack webhooks (Slack allows about one message a second per webhook).
- [x] A Slack webhook Trigger is out of scope: the webhook Trigger already supports the `slack` signature scheme (`triggers/signature.py`).
- [x] Tests mirror the Discord tests: success, credential kind mismatch, missing credential, 429 with Retry-After, fatal 404, no second post on retry and on Replay, URL and token redacted from output and errors.
- [x] The node appears in the editor's picker with a proper label and icon (the config form is generated).
- [x] All checks in `spec.md` pass.

## Comments

- Mirrors `nodes/discord.py`. Credential kind `slack_webhook` (`{url}`, path `/services/<T>/<B>/<token>`), test seam `SLACK_WEBHOOK_ORIGINS`. The `blocks` Template is typed `Any` (the resolved value can be any JSON type) and checked in `execute`, so a non-array fails `slack_invalid_blocks` before any post. The `slack_webhook` kind needed migration `0038_slack_webhook_kind` (the DB CHECK on `credentials.kind`).
