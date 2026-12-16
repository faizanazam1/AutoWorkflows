# Postgres is the queue

The `step_runs` table is the job queue. Workers claim Steps with `SELECT … FOR UPDATE SKIP LOCKED`. There is no broker: no Celery, RQ, Dramatiq or Redis. Enqueueing a Step happens in the same transaction as the state change that makes it runnable, so there is no outbox and no dual-write gap. The demo also runs on one free database. We accept a lower throughput ceiling than a dedicated broker would give, and we will measure that ceiling and state it in the design doc. Precedent: Oban, Graphile Worker, River.

The same claim query also picks up Suspended Steps whose `available_at` has passed and running Steps whose lease has expired. Timed wake-ups and crash recovery therefore keep working without the Scheduler.

> **Hosted plan.** "The demo also runs on one free database" was a hosting reason. The project now runs locally only ([ADR-0010](0010-local-only-no-deployment.md)); the other reasons (the atomic enqueue, no outbox) still hold.
