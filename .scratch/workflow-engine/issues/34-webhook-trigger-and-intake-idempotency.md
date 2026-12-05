# 34: Webhook Trigger and intake idempotency

**What to build:** External systems start Runs through a webhook URL, and retries are safe.

**Blocked by:** 12 (Publish, versions, enable, archive and rollback), 13 (Engine tracer bullet)

**Status:** ready-for-agent

- [ ] Webhook Triggers have `/hooks/{token}` URLs (32-byte base64url); rotation revokes the old token immediately and is audited
- [ ] A valid POST or PUT with a JSON, form or text body returns 202 with the Run id
- [ ] Responses: 404 for an unknown token, 410 for a disabled or archived Workflow, 413 over 1 MB, 415 for an unsupported content type
- [ ] Deduplication uses only the `Idempotency-Key` header or a header configured on the Trigger: same body returns 200 with the existing Run id; a different body returns 409
- [ ] Body-hash deduplication is opt-in per Trigger
- [ ] Root Nodes receive the payload as `trigger`
