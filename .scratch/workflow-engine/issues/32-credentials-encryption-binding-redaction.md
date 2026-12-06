# 32: Credentials: encryption, binding, redaction

**What to build:** Owners store API secrets that are encrypted, write-only, unreachable from Templates, and scrubbed from everything the API shows.

**Blocked by:** 16 (HTTP Node with the SSRF guard), 14 (Run events and live SSE)

**Status:** resolved

- [x] Credentials are AES-256-GCM with a fresh 96-bit nonce and AAD `workspace_id || credential_id`; copying ciphertext to another row fails to decrypt
- [x] The `SECRET_KEYS` keyring encrypts with the first key and decrypts with any; startup refuses to run if the canary doesn't decrypt
- [x] The credential API is write-only, and deleting a credential lists the Workflows that reference it
- [x] The HTTP Node binds credentials through typed fields (bearer, header, basic, query param); Templates have no way to read credentials
- [x] Raw, base64 and URL-encoded secret values never appear in logs, errors, stored input or output; tests assert this through the API
- [x] A Step whose credential is missing fails fatally with `missing_credential`

## Comments

- Lead decisions: `SECRET_KEYS` has no default; an unset value fails startup (the dev key is set explicitly by docker-compose, `.env.example` and the tests). Secret values under 4 characters are refused at save, since they could not be redacted. Executor exceptions are logged as type plus scrubbed message, without a traceback.
- Known limits, accepted for now: a secret appearing as a bare JSON number is not scrubbed; a secret in a trigger payload is unknown to the redactor until a credential fetch registers it; `used_by` scans the Workspace's Workflows without an index.
