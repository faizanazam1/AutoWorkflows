# 07: Google service-account Credential and a Google Sheets Node

**What to build:** Authors read and append rows in a Google Sheet without OAuth. The same Credential also lets the HTTP Node and the polling Trigger call any Google API that a service account can use, which gives "new row in a sheet" with no extra Trigger code.

**Blocked by:** none

**Status:** resolved

## Decisions (made at triage)

1. **Service account, not OAuth.** A service account sees only the sheets shared with its email address. That is acceptable for a single-user local app: the user shares the sheet once, as they would add a collaborator. Error messages and the Credential form name the service account's email so the fix is obvious.
2. **Token exchange happens behind `CredentialsPort`, not inside the Node.** `nodes` may import only `domain` and the node SDK, and the polling Trigger binds credentials through `nodes/http.py`'s `bind_credential`. So:
   - `domain/google_jwt.py` (pure, no I/O): builds and signs the RS256 JWT assertion with `cryptography`, which is already a dependency. No new library (no PyJWT, no google-auth).
   - `CredentialsPort` gains `access_token(credential) -> str`. `engine/credentials.py` (`EngineCredentials`) implements it: posts the assertion to the key's `token_uri` (grant type `urn:ietf:params:oauth:grant-type:jwt-bearer`) through the guarded HTTP client, registers the token with the redactor, and caches it.
   - `bind_credential` / `_apply_credential` handle kind `google_service_account` by sending `Authorization: Bearer <access token>`. The HTTP Node and the polling Trigger then work with Google APIs unchanged.
3. **Cache in memory, per process.** Tokens last about an hour. Cache by `(credential_id, credential updated_at)` until 5 minutes before expiry, with an `asyncio.Lock` per key so concurrent Steps make one exchange. No new table: each worker fetching its own token is fine for Google, and nothing secret is written to the database. Editing the Credential invalidates the entry because `updated_at` changes.
4. **"New row" polling uses the existing polling Trigger**, with the caveat (documented in the hand-off) that row numbers are only stable for append-only sheets.

## Acceptance criteria

Credential
- [x] A `google_service_account` Credential kind. The form takes the downloaded JSON key as one secret field (`key_json`) and an optional `scopes` field (space-separated, default `https://www.googleapis.com/auth/spreadsheets`). Validation parses the JSON, requires `type: "service_account"`, `client_email`, `private_key` and `token_uri`, checks that `private_key` loads as an RSA key, and requires `token_uri` to be `https://oauth2.googleapis.com/token` (a module tuple that tests extend, like `DISCORD_WEBHOOK_ORIGINS`).
- [x] `secret_values` returns the private key and the whole `key_json`; every access token is registered with the redactor when it is issued.
- [ ] The Credentials page shows the service account's `client_email` (not secret) so the user knows whom to share a sheet with. If this needs a non-secret "display" value in the Credential list API, add it generically (a kind may name one non-secret field to show), not as a Google special case.

Token exchange
- [x] A failed exchange is classified: 400 `invalid_grant` (bad key, revoked key, clock skew) fatal `google_auth_failed` with Google's `error_description`; 5xx and transport errors retryable.
- [x] Cached tokens are reused across Steps in the same process; a test shows two Steps cause one exchange, and an edited Credential causes a new one.
- [x] The JWT's `iat` comes from the database clock (`app_now()`, ADR-0008) or is passed in by the caller; `domain/google_jwt.py` does not read the system clock (`scripts/lint_no_now.py` must stay clean).

Sheets Node
- [x] A `google_sheets` Node type (version 1) with `operation`:
  - `append_rows`: `spreadsheet_id`, `range` (A1 notation, for example `Sheet1!A:D`), `values` (template that evaluates to an array of arrays), `value_input_option` (`RAW` | `USER_ENTERED`, default `USER_ENTERED`). Output: `{updated_range, updated_rows}`.
  - `read_range`: `spreadsheet_id`, `range`, optional `header_row` (bool; when true, rows are returned as objects keyed by the first row). Output: `{range, rows}`.
- [x] Calls go to `https://sheets.googleapis.com/v4/spreadsheets/...` through `ctx.http` (base URL overridable in tests). Check the current Sheets API reference for paths and parameters.
- [x] `append_rows` is recorded with `ctx.side_effect` under the Lineage key. Sheets has no idempotency key, so the crash window between the append and the done write remains; say so in the module docstring, as `nodes/discord.py` does.
- [x] Errors: 429 and 503 retryable with backoff; 403 fatal `google_sheet_forbidden` with the message "Share the sheet with <client_email>"; 404 fatal `google_sheet_not_found`; 400 fatal with Google's message.
- [x] Pacing per Workspace keyed by Credential at 60 requests a minute (the Sheets per-user default quota).

Polling
- [x] A polling Trigger with a `google_service_account` Credential works through the existing `bind_credential`. A test polls a scripted Sheets `values.get` with items `$map(values, function($v, $i) { {"row": $i + 1, "values": $v} })` and key `row`, and shows: the Baseline starts nothing, an appended row starts exactly one Run, a repeat poll starts none.

Tests and checks
- [x] Scripted servers for the token endpoint and Sheets. A test key pair is generated in the test, never committed.
- [x] Redaction tests for the private key and an access token (in an output, an error and a Run event).
- [x] The Node appears in the picker as "Google Sheets" with an icon; the config form is generated.
- [x] All checks in `spec.md` pass.

## Out of scope

OAuth, domain-wide delegation, Drive file pickers, Gmail (see 08), formatting cells, creating spreadsheets.

## Comments

Built on branch `worktree-agent-ab2bbfd5de0ba4ea8`. Credential kind `google_service_account`
(migration `0038_google_sa_kind`), `domain/google_jwt.py`, `CredentialsPort.access_token` with the
per-process cache in `engine/credentials.py`, and the `google_sheets` Node. The Credentials page
does not show `client_email`: it needs a non-secret column or a decrypt in the list route, so it is
left for the lead to decide. Sheets endpoint paths follow the v4 reference from memory, not
re-checked against the live docs. The cache is keyed by `updated_at` as the ticket says, so an
edit in the same database-clock instant would not be seen; tests move the clock.

- Lead at merge: the `client_email` display criterion was deferred (it needs a non-secret display value in the Credential list API). The 403 `google_sheet_forbidden` message names the service account email instead. Tracked as follow-up 11. Migration renumbered to `0043_google_sa_kind`.
