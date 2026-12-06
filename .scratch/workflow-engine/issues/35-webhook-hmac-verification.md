# 35: Webhook HMAC verification

**What to build:** Authors make sure only genuine senders can start their Workflow.

**Blocked by:** 34 (Webhook Trigger and intake idempotency), 32 (Credentials: encryption, binding, redaction)

**Status:** resolved

- [x] HMAC configuration per Trigger: secret (a credential), header, `sha256` or `sha1`, hex or base64, optional prefix, optional timestamp header with ±5 min tolerance
- [x] The signature is computed over the raw body bytes and compared in constant time
- [x] Tests cover GitHub, Stripe, Slack and Shopify style signatures, including bad signatures and stale timestamps

## Comments

- Config in `triggers.config.hmac`; signing secret is a bearer credential's token. Schemes: generic, stripe, slack (Shopify = generic + base64). Signature checked before parsing/idempotency; freshness only after a match. Lead follow-up done: a credential used by a webhook's HMAC now counts in `used_by` and needs `confirm=true` to delete. Generic signing over `body` with a timestamp header does not enforce freshness (documented).
