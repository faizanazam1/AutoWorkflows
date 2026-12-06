# 34: Webhook Trigger and intake idempotency

**What to build:** External systems start Runs through a webhook URL, and retries are safe.

**Blocked by:** 12 (Publish, versions, enable, archive and rollback), 13 (Engine tracer bullet)

**Status:** resolved

- [x] Webhook Triggers have `/hooks/{token}` URLs (32-byte base64url); rotation revokes the old token immediately and is audited
- [x] A valid POST or PUT with a JSON, form or text body returns 202 with the Run id
- [x] Responses: 404 for an unknown token, 410 for a disabled or archived Workflow, 413 over 1 MB, 415 for an unsupported content type
- [x] Deduplication uses only the `Idempotency-Key` header or a header configured on the Trigger: same body returns 200 with the existing Run id; a different body returns 409
- [x] Body-hash deduplication is opt-in per Trigger
- [x] Root Nodes receive the payload as `trigger`

## Comments

- Implemented. Webhook tokens are stored in plaintext (a viewable URL capability) and looked up through a SELECT-only policy; URLs are hidden from viewers. Trigger payload = {body, headers (minus cookie/authorization/x-forwarded-*), query, method}.
