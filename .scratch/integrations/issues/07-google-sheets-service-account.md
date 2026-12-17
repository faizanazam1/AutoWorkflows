# 07: Google Sheets Node with a service-account Credential

**What to build:** Authors append rows to and read ranges from a Google Sheet, without OAuth.

**Blocked by:** none

**Status:** needs-triage

## Why needs-triage

Decide before building:
1. A service account only sees sheets shared with its email address. Is that acceptable UX for this project, given it avoids OAuth entirely?
2. Signing the JWT needs RSA (RS256). Pick the library (`cryptography` is likely present through other dependencies; confirm in `uv.lock`) and where the signing lives: in `infra`, behind a port on `StepContext`, since `nodes` may import only `domain` and the node SDK.

## Sketch

- A `google_service_account` Credential kind stores the service-account JSON key fields (`client_email`, `private_key`, `token_uri`). `private_key` is secret and redacted, and validation refuses a key that does not parse.
- The engine exchanges a signed JWT for an access token at `token_uri` (scope `https://www.googleapis.com/auth/spreadsheets`), caches it until shortly before expiry, and refreshes it under a row lock so concurrent Steps don't race. The token is registered with the redactor.
- A `google_sheets` Node with operations `append_rows` (`spreadsheet_id`, `range`, `values` as a template that evaluates to an array of arrays) and `read_range`. Calls go through `ctx.http` to `sheets.googleapis.com`.
- `append_rows` is recorded with `ctx.side_effect`. Sheets has no idempotency key, so the crash window remains and is documented, as for Discord.
- 429 and 503 retryable with backoff; 403 (sheet not shared) fatal with a message that names the service account's email.
- "New row" triggering uses the existing polling Trigger against `read_range`, which needs the poll Trigger to accept this credential kind. Decide whether that is in this ticket or a follow-up.

## Acceptance criteria

To be written at triage.
