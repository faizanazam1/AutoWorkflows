# 35: Webhook HMAC verification

**What to build:** Authors make sure only genuine senders can start their Workflow.

**Blocked by:** 34 (Webhook Trigger and intake idempotency), 32 (Credentials: encryption, binding, redaction)

**Status:** ready-for-agent

- [ ] HMAC configuration per Trigger: secret (a credential), header, `sha256` or `sha1`, hex or base64, optional prefix, optional timestamp header with ±5 min tolerance
- [ ] The signature is computed over the raw body bytes and compared in constant time
- [ ] Tests cover GitHub, Stripe, Slack and Shopify style signatures, including bad signatures and stale timestamps
