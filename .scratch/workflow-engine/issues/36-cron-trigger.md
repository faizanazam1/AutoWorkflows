# 36: Cron Trigger

**What to build:** Authors schedule Workflows with cron in their own timezone, and downtime doesn't cause a burst of Runs.

**Blocked by:** 27 (Scheduler loop and Run timeouts), 12 (Publish, versions, enable, archive and rollback)

**Status:** ready-for-agent

- [ ] Cron Triggers take an expression and an IANA timezone (default UTC); the minimum interval is 5 min
- [ ] A time skipped by DST doesn't fire; a time that occurs twice fires once
- [ ] The scheduler loop claims due Triggers with SKIP LOCKED and creates the Run keyed `(trigger_id, fire_time)` in the same transaction that advances `next_fire_at`
- [ ] Missed fires collapse into one Run within a 1-hour `misfire_grace`; older misses are skipped and logged
- [ ] Disabled Workflows don't fire; editing the expression recomputes `next_fire_at`
