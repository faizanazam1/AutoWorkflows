# 36: Cron Trigger

**What to build:** Authors schedule Workflows with cron in their own timezone, and downtime doesn't cause a burst of Runs.

**Blocked by:** 27 (Scheduler loop and Run timeouts), 12 (Publish, versions, enable, archive and rollback)

**Status:** resolved

- [x] Cron Triggers take an expression and an IANA timezone (default UTC); the minimum interval is 5 min
- [x] A time skipped by DST doesn't fire; a time that occurs twice fires once
- [x] The scheduler loop claims due Triggers with SKIP LOCKED and creates the Run keyed `(trigger_id, fire_time)` in the same transaction that advances `next_fire_at`
- [x] Missed fires collapse into one Run within a 1-hour `misfire_grace`; older misses are skipped and logged
- [x] Disabled Workflows don't fire; editing the expression recomputes `next_fire_at`

## Comments

- Lead: own stdlib cron parser in `domain/cron.py` (no dependency): 5 fields, lists, ranges, `*/n` and `a-b/n`, no names. DST gaps are skipped and repeated times fire once at fold=0.
- Validation errors are problem `invalid_trigger_config` with `errors[].code` one of `cron_invalid`, `timezone_invalid`, `cron_interval_too_short`, matching the other trigger checks.
- Run payload is `{fire_time, expression, timezone}`; idempotency key `cron:{trigger_id}:{fire_time}`. Refusals (concurrency drop, quota, storage) are logged and the trigger still advances. Not yet covered by an integration test.
- `POST /triggers/{id}/rotate` on a cron trigger is 409 `not_a_webhook`.
