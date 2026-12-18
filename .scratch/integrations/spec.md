# Spec: Outbound integrations, round two

Status: ready-for-agent

Vocabulary follows `GLOSSARY.md`. Builder rules are in `docs/agents/conventions.md`. The decisions in `docs/adr/` apply, above all ADR-0010 (local only, no deployment).

## Problem Statement

The engine can talk to the outside world through the HTTP Node, the Email Node and the Discord Node. A user who wants Slack, Telegram, an AI step or reliable email has to hand-build HTTP requests, and loses what the dedicated Nodes give: credential-only secrets, redaction, a side-effect record that stops a duplicate send on retry or Replay, provider-aware 429 handling and per-Workspace pacing.

One existing behaviour also misleads: an Email Node with no `smtp` Credential and no `BREVO_API_KEY` writes the message to the log, and the Step succeeds as if the email had been sent.

## Solution

Add a few dedicated Node types and Credential kinds that reuse the shared pieces the engine already has. No new engine machinery is needed:

- `ctx.http`, the SSRF-guarded client (nodes never open sockets)
- `domain/retries.py` (status and transport error classification, `parse_retry_after`)
- `Fail(retryable=..., retry_after_s=...)` and the engine's backoff (4 Attempts by default)
- `NodeType.rate_limit` and `rate_limit_key` (per-Workspace pacing)
- `ctx.side_effect.begin/finish` under the Lineage key (no duplicate side effect on retry or Replay)
- the Credential kind registry in `domain/credentials.py`, which drives `GET /credential-kinds` and the generated Credential form, and `secret_values`, which feeds the redactor
- the polling Trigger (`triggers/poll.py`, `engine/poll_trigger.py`): baseline, seen-set de-duplication, failure disable

`nodes/discord.py` (with `tests/nodes/test_discord.py`) is the reference implementation every new messaging Node follows.

## Tickets

| # | Ticket | Status |
|---|--------|--------|
| 01 | Email Node says when a message was only logged | resolved |
| 02 | Slack Node | resolved |
| 03 | Telegram Node | resolved |
| 04 | AI Node (Claude, OpenAI, Gemini, OpenAI-compatible) | resolved |
| 05 | Resend as an Email Node transport | resolved |
| 06 | Example: GitHub releases to Discord with a polling Trigger | resolved |
| 07 | Google service-account Credential and a Google Sheets Node | resolved |
| 08 | IMAP source for the polling Trigger (Gmail with an app password) | resolved |

01 to 04 and 06 to 08 are independent of each other; 05 waits on 01. 07 and 08 record their design decisions at the top of the ticket.

## Follow-ups found during the build

| # | Follow-up | Status |
|---|-----------|--------|
| 09 | Documentation: README node list, `docs/local.md` (email delivery options incl. Resend and the `delivery` field, Google service accounts, IMAP/Gmail app passwords), `docs/design.md` outbound and rate-limit tables, GLOSSARY terms (AI Node, provider adapter), an ADR for "Nodes call provider APIs through `ctx.http`, not provider SDKs" | needs-triage |
| 10 | The SMTP sender (`infra/email.py`) connects without the address guard that HTTP and IMAP use (`infra/http.vet_host`) | needs-triage |
| 11 | Show a `google_service_account` Credential's `client_email` on the Credentials page (a generic non-secret display field in the Credential list API) | needs-triage |

## Out of scope

- **OAuth sign-in and token refresh.** Too costly for a single-user local app. 07 and 08 reach Google without it. Revisit only if a required provider offers no static credential.
- **Dedicated Nodes for read-mostly APIs** (Notion, Airtable, HubSpot private app tokens, Stripe). The HTTP Node with a `bearer` or `header` Credential covers them. A dedicated Node is worth it only for a side effect that needs de-duplication and pacing.
- Provider SDKs inside Nodes. Every outbound request goes through `ctx.http` (see 04).
- Deployment config, hosting docs or platform files (ADR-0010).

## Rules for every ticket in this effort

- Read `docs/agents/conventions.md` first. Tests go through the HTTP API and DB state, never mocks of the database, no sleeps. Outbound calls go to a scripted server reached through a test seam, the way `tests/nodes/test_discord.py` extends `DISCORD_WEBHOOK_ORIGINS`. Production defaults stay unchanged.
- A new Node type is added to `nodes/builtin.py`. A new Credential kind is added to `CredentialKind`, `CREDENTIAL_KINDS`, `_MODELS`, `_check_kind_rules` and `secret_values` in `domain/credentials.py`. Give fields a `json_schema_extra` label when the generated label would be poor.
- No secret value may appear in a Step's output, error, log line or Run event. Each new kind gets a redaction test.
- Done means: `uv run ruff check .`, `uv run ruff format --check .`, `uv run lint-imports`, `uv run pyright`, `uv run python scripts/lint_no_now.py` and `uv run pytest -q` all pass, plus `npm run check`, `npm run build` and `npm test` in `frontend/` when the ticket touches the frontend. Do not skip, disable or loosen a test to get green.
- Do not edit `GLOSSARY.md`, `docs/`, `README.md` or `CLAUDE.md`. List documentation impact in the hand-off report instead.
- Hand-off report: each acceptance criterion met or not (with a reason), commands run and results, documentation impact, anything unsure.
