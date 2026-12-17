# 05: Resend as an Email Node transport

**What to build:** A user can send real email from the Email Node with an API key per Workspace, without running or configuring an SMTP server and without server environment variables.

**Blocked by:** 01 (its `delivery` field gains a new value here)

**Status:** ready-for-agent

## Context

Today the Email Node takes an optional `smtp` Credential, otherwise falls back to the engine's sender (Brevo from `BREVO_API_KEY`, SMTP settings, or the log). An HTTP API transport per Credential is more reliable than SMTP from a home network, and Resend accepts an `Idempotency-Key` header, which closes the duplicate-send window the Email Node's docstring describes (crash between send and the done write). Confirm the header name and its retention window in Resend's current API docs.

## Acceptance criteria

- [ ] A `resend` Credential kind stores `{api_key, from}`. `api_key` is secret and redacted; `from` is a sender address checked with the existing `domain/email_addresses` parsing.
- [ ] The Email Node's `credential_id` accepts kind `smtp` or `resend`. With `resend` it sends `POST https://api.resend.com/emails` with `Authorization: Bearer <api_key>` through the engine's email port (`infra/email.py`), which uses the guarded HTTP client, the way the Brevo sender does.
- [ ] Every send carries `Idempotency-Key: <Lineage key>`, so a resend after a crash does not deliver twice.
- [ ] Output `delivery: "resend"` and the provider's message id.
- [ ] Error mapping: 429 retryable with `Retry-After`; 5xx retryable; 401/403 fatal `email_unauthorized`; 422 (bad from or recipient) fatal with the provider's message.
- [ ] The base URL is overridable in tests; tests use a scripted server. Cover success, idempotency header present and equal across Attempts, 429, 422, redaction.
- [ ] All checks in `spec.md` pass.

## Notes

If a second provider is wanted later, the same shape fits Brevo (`api-key` header), turning today's env-only Brevo path into a Credential too.
