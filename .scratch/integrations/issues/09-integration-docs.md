# 09: Document the integrations

**What to build:** The README, `docs/local.md`, `docs/design.md`, `GLOSSARY.md` and the ADRs describe what tickets 01–08, 10 and 11 added, accurately and in the project's existing voice.

**Blocked by:** none (all other integrations tickets are resolved)

**Status:** ready-for-agent

## Rules for this ticket

- This ticket is the one place where `README.md`, `docs/`, `GLOSSARY.md` and `docs/adr/` **are** edited. Do not change code, tests, `CLAUDE.md` or other tickets.
- **Every statement must be checked against the code**, not copied from ticket text: the tickets were written before the build, and several details changed during it. Each ticket's `## Comments` section records what changed. When the code and a ticket disagree, the code wins.
- Match the existing style: short plain sentences, the glossary's vocabulary (Node, Run, Step, Trigger, Credential, Lineage, …), no marketing tone. Read `.claude/skills/domain-modeling/` for how glossary entries and ADRs are written here; ADRs are short (see `docs/adr/0013-trigger-cards-are-not-nodes.md`).
- ADR-0010: the project runs locally only. Add no deployment or hosting text.

## What to cover

**`README.md`**
- [ ] The Node list includes Slack, Telegram, AI, and Google Sheets; the Triggers mention the IMAP polling source; the Email Node mentions Resend. Point to `examples/` for the GitHub-releases-to-Discord example.

**`docs/local.md`** (how to use it locally)
- [ ] Email delivery: the four ways a message leaves (an `smtp` Credential, a `resend` Credential, the service's `smtp_*` settings, `BREVO_API_KEY`) and the default of writing it to the log; what the `delivery` and `note` output fields mean and the "Logged only, not sent" badge.
- [ ] Google: create a service account, download its JSON key, create a `google_service_account` Credential, share each sheet with the email the Credentials page shows. The same Credential works in the HTTP Node and the polling Trigger for other Google APIs (with the right scopes).
- [ ] Gmail / IMAP: the IMAP polling source, `imap.gmail.com:993` with SSL and an app password (needs 2-Step Verification; an admin can disable app passwords). Polling never marks mail as read.
- [ ] AI Node: one Credential kind per provider; the provider is the Credential's kind; a local Ollama or LM Studio via an `openai_compatible` Credential and its base URL (no key needed).
- [ ] Credentials page display line, and that Credentials saved before ticket 11 show it only after their secret is replaced.
- [ ] Strict network mode (`HTTP_STRICT_NETWORK`): it now also applies to IMAP hosts and to `smtp` Credentials (not to the service's `smtp_*` settings).

**`docs/design.md`** (engine design)
- [ ] Outbound integrations / rate-limit tables: Slack 60/min per Workspace, Telegram 30/min per Workspace, AI 50/min per Credential, Google Sheets 60/min per Credential (check each in code).
- [ ] Side effects / idempotency: which Nodes record a side effect, the remaining crash window per provider, Resend's `Idempotency-Key` closing it, and the AI Node recording the answer so a Replay returns it.
- [ ] Credential kinds list and the Google access-token exchange (signed JWT, in-process cache, refreshed before expiry, keyed by `updated_at`, tokens registered with the redactor).
- [ ] Polling: the `source` field (`http` | `imap`), the `poll_state` column, the `UIDVALIDITY:UID` dedupe key and re-baseline on a UIDVALIDITY change.
- [ ] SSRF guard: `vet_host` shared by HTTP, the IMAP source and `smtp` Credential sends; connections pinned to the checked address with TLS verified against the hostname.
- [ ] The `credentials.display_value` column and its "never a secret" rule.

**`GLOSSARY.md`**
- [ ] Add only terms the code and UI actually use and that a reader would otherwise misread. Candidates: **Provider adapter**, **Polling source**, **Display value**. Follow the existing entry format (definition plus `_Avoid_:` line). Do not add product names as terms.

**ADRs** (new files, next numbers after 0013)
- [ ] `0014-nodes-call-providers-through-the-guarded-client.md`: Nodes build provider requests themselves through `ctx.http` instead of using provider SDKs (SSRF guard, redaction, tracing, one retry and pacing model); cost: request shapes are ours to keep current.
- [ ] `0015-google-service-accounts-not-oauth.md`: Google access through service-account keys instead of OAuth sign-in (single local owner, no redirect flow, no refresh-token storage); cost: each sheet must be shared with the service account, and personal Gmail is reached through IMAP app passwords instead.
- [ ] Update `docs/adr/0010-local-only-no-deployment.md` where it says outbound rate limits remain only for Discord and HTTP.

## Done means

- `uv run pytest -q -p no:cacheprovider tests/test_openapi_fresh.py` still passes (nothing generated changed) and `git diff --stat` shows only Markdown files plus this ticket.
- Hand-off report lists each checkbox, and every place where the code differed from a ticket's text.
