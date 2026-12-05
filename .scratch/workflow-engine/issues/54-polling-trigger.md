# 54: Polling Trigger

**What to build:** Authors react to APIs without webhooks by polling them for new items.

**Blocked by:** 31 (Jobs queue, retention and space guard), 16 (HTTP Node with the SSRF guard), 32 (Credentials: encryption, binding, redaction)

**Status:** ready-for-agent

- [ ] A `poll_trigger` Job makes the request through the HTTP executor (SSRF guard and credentials included) and extracts `items` and `dedupe_key` with Expressions
- [ ] New keys are found with an insert-on-conflict seen-set, and each new key gets one Run with key `poll:{trigger_id}:{key_hash}` in the same transaction
- [ ] The Baseline poll records keys and starts no Runs
- [ ] At most 50 Runs per poll; the minimum interval is 5 min
- [ ] After 10 consecutive failures the Trigger is disabled, with the reason shown
- [ ] Seen keys are kept for 30 days or the newest 10,000 per Trigger
