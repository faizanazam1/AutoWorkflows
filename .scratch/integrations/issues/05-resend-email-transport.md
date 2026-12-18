# 05: Resend as an Email Node transport

**What to build:** A user can send real email from the Email Node with an API key per Workspace, without running or configuring an SMTP server and without server environment variables.

**Blocked by:** 01 (its `delivery` field gains a new value here)

**Status:** ready-for-agent

## Context

Today the Email Node takes an optional `smtp` Credential, otherwise falls back to the engine's sender (Brevo from `BREVO_API_KEY`, SMTP settings, or the log). An HTTP API transport per Credential is more reliable than SMTP from a home network, and Resend accepts an `Idempotency-Key` header, which closes the duplicate-send window the Email Node's docstring describes (crash between send and the done write). Confirm the header name and its retention window in Resend's current API docs.

## Acceptance criteria

- [x] A `resend` Credential kind stores `{api_key, from}`. `api_key` is secret and redacted; `from` is a sender address checked with the existing `domain/email_addresses` parsing.
- [x] The Email Node's `credential_id` accepts kind `smtp` or `resend`. With `resend` it sends `POST https://api.resend.com/emails` with `Authorization: Bearer <api_key>` through the engine's email port (`infra/email.py`), which uses the guarded HTTP client, the way the Brevo sender does.
- [x] Every send carries `Idempotency-Key: <Lineage key>`, so a resend after a crash does not deliver twice.
- [x] Output `delivery: "resend"` and the provider's message id.
- [x] Error mapping: 429 retryable with `Retry-After`; 5xx retryable; 401/403 fatal `email_unauthorized`; 422 (bad from or recipient) fatal with the provider's message.
- [x] The base URL is overridable in tests; tests use a scripted server. Cover success, idempotency header present and equal across Attempts, 429, 422, redaction.
- [x] All checks in `spec.md` pass.

## Notes

If a second provider is wanted later, the same shape fits Brevo (`api-key` header), turning today's env-only Brevo path into a Credential too.

## Comments

- `resend` Credential (`{api_key, from}`; `from` is one bare address, checked with `parse_recipients`). The field is `from_address` in Python with alias `from`; `parse_secret` dumps by alias. Migration `0039_resend_kind` (DB CHECK on `credentials.kind`).
- `ResendEmailSender` (`infra/email.py`) posts to `RESEND_BASE_URL` + `/emails` through the guarded client (`EmailService.client`, the same client the API and worker share). `send(...)` on every sender takes `idempotency_key`; only Resend uses it. The port (`EmailPort.send`) gains `resend: ResendServer` and `idempotency_key`.
- Error mapping: 401/403 `email_unauthorized` (fatal), 422 `email_rejected` (fatal, provider's message), 429 `email_rate_limited` (retryable, Retry-After), other 5xx retryable, other 4xx fatal.
- Tests: `tests/nodes/test_email_resend.py`. `tests/api/test_credential_kinds.py` needed a `resend` sample value (its generic sample is not an address).
- Documentation impact: `docs/local.md` should mention the Resend Credential kind as a delivery option.
