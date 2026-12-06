# 54: Polling Trigger

**What to build:** Authors react to APIs without webhooks by polling them for new items.

**Blocked by:** 31 (Jobs queue, retention and space guard), 16 (HTTP Node with the SSRF guard), 32 (Credentials: encryption, binding, redaction)

**Status:** resolved

- [x] A `poll_trigger` Job makes the request through the HTTP executor (SSRF guard and credentials included) and extracts `items` and `dedupe_key` with Expressions
- [x] New keys are found with an insert-on-conflict seen-set, and each new key gets one Run with key `poll:{trigger_id}:{key_hash}` in the same transaction
- [x] The Baseline poll records keys and starts no Runs
- [x] At most 50 Runs per poll; the minimum interval is 5 min
- [x] After 10 consecutive failures the Trigger is disabled, with the reason shown
- [x] Seen keys are kept for 30 days or the newest 10,000 per Trigger

## Comments

- Lead: disabled = `disabled_at` set and `next_fire_at` NULL, with `disabled_reason` in the API body. Saving the config re-enables with a fresh Baseline; a non-runnable Workflow is not polled and is re-baselined when it becomes runnable, so there is no burst.
- Job dedupe key includes a `poll_generation` that increments on each Baseline reset.
- Not done: the HTTP Node's per-host rate limit does not apply to poll requests. Each trigger polls at most every 5 min, so it is left out on purpose.
