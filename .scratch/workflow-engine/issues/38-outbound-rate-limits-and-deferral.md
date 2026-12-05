# 38: Outbound rate limits and Deferral

**What to build:** Throttled Steps wait for their turn instead of failing or using up retries. Webhook intake is rate-limited too.

**Blocked by:** 16 (HTTP Node with the SSRF guard), 34 (Webhook Trigger and intake idempotency)

**Status:** ready-for-agent

- [ ] Token buckets are keyed by each Node type's `rate_limit_key` (for example per integration host)
- [ ] An Attempt begins only after the bucket check; an empty bucket defers the Step to `queued` at refill time, with no Attempt and no retry budget used
- [ ] The Step's `deferrals` counter is visible through the API
- [ ] Webhook intake allows 60/min per Trigger, then returns 429
