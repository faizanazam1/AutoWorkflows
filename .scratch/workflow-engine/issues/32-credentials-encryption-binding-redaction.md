# 32: Credentials: encryption, binding, redaction

**What to build:** Owners store API secrets that are encrypted, write-only, unreachable from Templates, and scrubbed from everything the API shows.

**Blocked by:** 16 (HTTP Node with the SSRF guard), 14 (Run events and live SSE)

**Status:** ready-for-agent

- [ ] Credentials are AES-256-GCM with a fresh 96-bit nonce and AAD `workspace_id || credential_id`; copying ciphertext to another row fails to decrypt
- [ ] The `SECRET_KEYS` keyring encrypts with the first key and decrypts with any; startup refuses to run if the canary doesn't decrypt
- [ ] The credential API is write-only, and deleting a credential lists the Workflows that reference it
- [ ] The HTTP Node binds credentials through typed fields (bearer, header, basic, query param); Templates have no way to read credentials
- [ ] Raw, base64 and URL-encoded secret values never appear in logs, errors, stored input or output; tests assert this through the API
- [ ] A Step whose credential is missing fails fatally with `missing_credential`
