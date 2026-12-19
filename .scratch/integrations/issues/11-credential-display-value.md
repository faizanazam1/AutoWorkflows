# 11: Credentials show a non-secret display value

**What to build:** The Credentials page shows one helpful non-secret detail under each Credential's name, most importantly a Google service account's email ("Share sheets with bot@project.iam.gserviceaccount.com").

**Blocked by:** none

**Status:** resolved

## Decisions

- **Derived, not a form field.** A Google key's `client_email` lives inside the secret `key_json`, so a "mark a field as display" flag cannot work. Instead `domain/credentials.py` gets a pure function `display_value(kind, secret) -> str | None`:
  - `google_service_account`: the key's `client_email`
  - `smtp` and `imap`: `username@host:port` when a username is set, else `host:port`
  - `openai_compatible`: the `base_url`
  - `resend`: the `from` address
  - every other kind: `None` (tokens, keys and webhook URLs are secret, and nothing else is useful)
  The function must never return a secret value: a test asserts that for every kind the result contains none of `secret_values(kind, secret)`.
- **Stored in plaintext next to the ciphertext.** New nullable column `credentials.display_value TEXT` (migration chained after the current head `0043_google_sa_kind`; update `infra/schema.py` and the head assertion in `tests/test_migrations.py`). The API computes it when a Credential is created and when its secret is replaced; a rename without a new secret keeps it.
- **No backfill.** Credentials saved before this change show nothing until their secret is next replaced. (The migration cannot decrypt: it has no keyring.) Say so in the hand-off.
- **API:** the Credential response model gains `display_value: string | null` on list, get, create and update. Regenerate OpenAPI and TS types (`cd frontend && npm run gen:api`).
- **UI:** `frontend/src/pages/CredentialsPage.tsx` shows it as muted secondary text under the name. For `google_service_account` prefix it with "Share sheets with ". Keep it to existing components and styles.

## Acceptance criteria

- [x] `display_value` exists with the mapping above; unit tests per kind, plus the "never contains a secret value" test across all kinds.
- [x] Migration adds the column; schema and head assertion updated.
- [x] Create and replace-secret store it; rename keeps it; list/get return it; an old row with NULL returns `null`. API tests cover these.
- [x] Credentials page shows it (Testing Library test for a Google Credential showing "Share sheets with bot@…", and for a Credential with no display value showing nothing extra).
- [x] RLS and tenant rules unchanged (the column is on an existing tenant table; the catalog guard test stays green).
- [x] All checks in `spec.md` pass, backend and frontend.

## Comments

- `display_value` is pure (domain/credentials.py) and stored in plaintext (migration 0044). No backfill: Credentials saved before this change show nothing until their secret is replaced. The credential routes return untyped dicts, so OpenAPI is unchanged; `CredentialSummary` in `frontend/src/api/credentials.ts` was edited by hand. Full backend suite: 1445 passed (load tests deselected by pyproject).
