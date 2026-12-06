# 38: Outbound rate limits and Deferral

**What to build:** Throttled Steps wait for their turn instead of failing or using up retries. Webhook intake is rate-limited too.

**Blocked by:** 16 (HTTP Node with the SSRF guard), 34 (Webhook Trigger and intake idempotency)

**Status:** resolved

- [x] Token buckets are keyed by each Node type's `rate_limit_key` (for example per integration host)
- [x] An Attempt begins only after the bucket check; an empty bucket defers the Step to `queued` at refill time, with no Attempt and no retry budget used
- [x] The Step's `deferrals` counter is visible through the API
- [x] Webhook intake allows 60/min per Trigger, then returns 429

## Comments

- HTTP default 30/min per host per Workspace (spec number). Deferral is a `step_status` event with `deferred: true`. Webhook bucket (60/min per Trigger) is checked before the body read and HMAC. No deferrals metric yet (ticket 56).
- Lead (code review): the outbound HTTP bucket is now per Workspace (30/min across all hosts), as the spec's quota table says, replacing the per-host key above. Limits come from the `AW_QUOTA_*` settings.
