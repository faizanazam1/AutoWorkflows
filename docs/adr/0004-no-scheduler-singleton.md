# No Scheduler singleton: every worker runs the scheduler loop

The original plan had a singleton Scheduler held by `pg_advisory_lock`. We dropped it. Its only remaining jobs are firing cron Triggers and enforcing Run timeouts, and both are made safe to run concurrently with `FOR UPDATE SKIP LOCKED` on the rows they act on, plus unique idempotency keys (`(trigger_id, fire_time)` for cron). Every worker process runs the scheduler loop every second. Timed wake-ups and lease recovery were already moved into the claim query (ADR-0001).

Reasons:
- Session-level advisory locks do not work through transaction-mode poolers. Several free Postgres hosts (Neon, Supabase on port 6543) put one in front.
- A singleton is one more process to keep alive and monitor.

This departs on purpose from Airflow's single-scheduler model.

> **Hosted plan.** The pooler reason came from free Postgres hosts. Locally there is no pooler ([ADR-0010](0010-local-only-no-deployment.md)), so only the second reason still applies; the decision is unchanged.
