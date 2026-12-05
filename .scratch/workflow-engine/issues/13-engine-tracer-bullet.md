# 13: Engine tracer bullet

**What to build:** The first end-to-end Run. An author starts a manual Run of a published linear Workflow, and the engine executes it to `succeeded` through the Postgres queue (ADR-0001, ADR-0002). This ticket introduces the Node SDK, the in-code registry, the worker runtime, and the harness's `run_until_idle()`. It uses a test-only scripted Node type whose outcome a test chooses.

**Blocked by:** 12 (Publish, versions, enable, archive and rollback), 03 (Test harness and database clock)

**Status:** ready-for-agent

- [ ] `POST` to start a manual Run with a JSON payload creates a Run and its Steps in one transaction; Root Steps are queued
- [ ] Workers claim Steps with `FOR UPDATE SKIP LOCKED`, set a fresh `lease_id`, and complete under a `lease_id` fence
- [ ] Every Step transition takes the Run row lock first; the `pending_steps` counter finalizes the Run exactly once
- [ ] A NOTIFY on commit wakes workers, with a 5 s fallback poll
- [ ] The Node SDK (`Complete`, `Fail` and `Suspend` result types, `StepContext`) and the registry exist; the test-only scripted Node type is registered only in the harness
- [ ] `GET` on a Run and its Steps returns their statuses, inputs and outputs
- [ ] `run_until_idle()` drains the queue in-process
