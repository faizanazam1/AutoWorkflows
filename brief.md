# Project Brief: Workflow Orchestration Engine (mini Zapier/n8n)

> **For the model reading this:** This brief summarises an earlier planning conversation with the same user. Treat the **Locked decisions** section as agreed, but challenge any decision if you find a concrete flaw, and say why. Treat **Open questions** as the agenda for a grilling session. The user wants to be questioned hard, one topic at a time, until every decision is specific enough to implement. **No code yet.** Pseudocode or SQL sketches are fine when they make a design concrete. Push for exact rules: status transitions, failure cases, numbers. Don't accept hand-waving from the user or from yourself.

---

## 1. About the user

- 2026 CS graduate building portfolio projects for Software Engineer roles.
- Strong: Python, FastAPI, PostgreSQL, Docker, pytest. Has used Apache Airflow.
- Moderate: React. Learning: TypeScript.
- **Budget: $0.** Free tiers only.
- No hard deadline.

## 2. What the project must prove

**Backend reliability engineering:** queues, retries with backoff, idempotency, dead-letter handling, per-step logs and run history, encrypted secret storage, rate limiting, and correct graph execution (including parallel branches).

Interview story: *"I used Airflow, then built my own orchestration engine to understand how it works."* Where possible, map concepts to Airflow: DAG, task instance ↔ `step_run`, trigger rules, scheduler, catchup, XCom ↔ step outputs.

The engine is the showcase. The UI matters for the demo but comes second.

## 3. Product scope

Users build workflows in a visual node editor. A job engine runs each workflow as a graph.

- **Triggers:** webhook, schedule (cron), manual, polling (deduplicated "new item" triggers; planned).
- **Steps (MVP):** HTTP request, transform data, condition/branch, send email, send Discord message.
- **Steps added for durable execution:** delay / wait until / wait for webhook or approval, loop (for-each), sub-workflow.
- **Deferred until the main project is complete:** LLM step, and later an AI agent node. Not in the MVP. Design nothing around it now, beyond the generic node interface.

## 4. Locked decisions

| Area | Decision | Reason |
|---|---|---|
| Queue | **Hand-rolled Postgres queue** using `SELECT … FOR UPDATE SKIP LOCKED`. No Celery, RQ, Dramatiq or Redis. Wrap it in a small `Queue` interface. | Cheapest: one free database. Atomic enqueue in the same transaction as state changes, so no outbox is needed. Building it yourself is the point. Precedent: Oban, Graphile Worker, River. |
| Tenancy | **Multi-tenant.** Workspaces are the tenant unit, and every table has a `workspace_id`. **Postgres Row-Level Security** as a second layer, from day one. | Real isolation is a showcase. Adding RLS later is painful. |
| Distribution | **Public demo URL + open source** (MIT or Apache-2.0). `docker compose up` works with no setup. All configuration through environment variables. | Recruiters can click through it, and developers can self-host. |
| Demo safety | Demo mode: per-workspace quotas, emails only to the account's own verified address, SSRF guard always on. Self-hosters can relax these with settings. | A public site that makes outbound HTTP requests and sends email will be abused. |
| Transform step | Safe expression language (JMESPath or JSONata style). **No user code execution.** | Security, and the scope stays small. |
| Loops | Planned now, because they're a main feature. **Built as child runs** (see §7). | Reuses all the reliability machinery, and sub-workflows come free. |
| Workflow versions | Immutable `workflow_versions`. Each run is pinned to the version it started on. | Editing a workflow never changes a run that's in progress. |
| Delivery guarantee | At-least-once. Approach effectively-once with idempotency keys. **Document exactly where the guarantee stops** (for example, Discord and email can't deduplicate on their side). | Being honest about the limits is the senior-level signal. |
| OAuth app integrations | Out of scope. Use API keys and incoming webhooks. | Every provider needs app registration and token refresh, which is a burden for a hosted demo. |

## 5. Architecture

Three processes from one Python codebase, plus the frontend:

- **API (FastAPI):** auth, workflow CRUD, webhook intake (fast 202 response with the run ID), run history, live logs over SSE.
- **Worker(s):** claim steps from Postgres with SKIP LOCKED, run them, commit the result and make child steps runnable **in one transaction**. You can run several workers.
- **Scheduler:** a singleton held by `pg_advisory_lock`. It fires cron triggers, re-queues steps whose lease has expired, enforces run timeouts, and resumes timed waits.
- **Frontend:** React + TypeScript + React Flow (xyflow).
- **Postgres:** holds all state *and* the queue.

All three backend processes can run as one process for a free-tier demo, and as separate services locally or when scaled.

## 6. Data model (draft)

| Table | Key columns / notes |
|---|---|
| `workspaces`, `users`, `memberships` | Roles: owner, editor, viewer |
| `workflows` | workspace_id, name, active_version_id |
| `workflow_versions` | **immutable**; graph JSONB (nodes, edges, per-node configuration) |
| `triggers` | type, config, webhook_token, cron, next_fire_at, polling cursor / seen-keys |
| `runs` | version_id, trigger_payload, status, `idempotency_key` (`UNIQUE(workflow_id, idempotency_key)`), deadline, **parent_run_id, parent_step_run_id, item_index, depth** |
| `step_runs` | **This table is also the queue.** `UNIQUE(run_id, node_id)`. status, `pending_deps`, `pending_children`, attempt, available_at, locked_by, locked_until, input, output (JSONB, size-capped), error |
| `step_attempts` | attempt_no, timings, outcome, error_class |
| `step_logs` | step_run_id, attempt_no, ts, level, msg (secrets redacted) |
| `credentials` | AES-GCM or Fernet ciphertext, nonce, key_version (for key rotation); master key from an environment variable |
| `side_effects` | idempotency_key, status, response: a "this was already sent" check for non-idempotent APIs |
| `rate_buckets` | token buckets for inbound and outbound rate limits, plus per-workspace quotas |
| `kv_store` | per-workspace key-value store (Tier 2) |
| `audit_log` | who changed what, per workspace |

**Dead-letter queue:** `status='dead'` on `step_runs`, plus a view and a replay action. No separate table.

## 7. Execution semantics (agreed direction)

- **Creating a run:** one transaction inserts the run and every `step_run`. Each `step_run` gets `pending_deps` set to its number of incoming edges. Roots start as `queued`.
- **Claiming:** SKIP LOCKED claim. Sets a lease (`locked_until`), increments `attempt`. The worker sends heartbeats to extend the lease.
- **Completing:** the update is fenced on `(id, attempt, locked_by)`, so a worker whose lease expired can't overwrite a newer attempt. In the same transaction, atomically decrement each child's `pending_deps … RETURNING`, and children that reach 0 become `queued`. This prevents a join being enqueued twice.
- **Branching:** a condition node marks the branches it didn't take as `skipped`, and the skip spreads downstream. Joins use **Airflow-style trigger rules**: `all_success` (default), `none_failed_min_one_success`, `all_done`.
- **Retries:** each node has a policy: max attempts, base delay, cap, full-jitter backoff. Errors are either retryable (network errors, timeouts, 5xx, 429 waiting for `Retry-After`) or fatal (other 4xx, template or validation errors, missing credentials). When retries run out, the step is marked `dead`.
- **Error handling per node:** retry, then follow an **error edge** to a fallback path, *or* continue on error, *or* fail the run. There is also a workspace-wide **error workflow** that runs whenever a run fails.
- **Idempotency:**
  - Webhook intake: the `Idempotency-Key` header, or a hash of the body.
  - Cron: the key `(trigger_id, fire_time)`, with `next_fire_at` advanced in the same transaction.
  - Outbound HTTP: an `Idempotency-Key` header of `run_id:node_id`.
  - Discord and email: a `side_effects` row written before sending and updated afterwards. A crash between the send and the update can still cause a duplicate, and that window is documented.
- **Rate limiting:** inbound (per API key or webhook → 429) and outbound (per integration; the step is pushed to a later time **without using up a retry attempt**).
- **Data between steps:** JSONB outputs with a size cap (around 256 KB), read with templates like `{{ steps.http_1.output.body.id }}`.
- **Durable waits:** a delay or wait-until sets a future `available_at`. Wait-for-webhook or approval puts the step in `waiting` with a resume token. Waits survive restarts and redeploys.
- **Loops and sub-workflows as child runs:** the loop body is its own graph or version. The Loop step creates N child runs (`parent_step_run_id`, `item_index`), moves to `waiting` with `pending_children = N`, and starts at most K children at a time. Each child that finishes atomically decrements its parent's counter. At 0 the Loop step moves to `aggregating` and collects outputs in item order. Failure policy: fail fast (cancel remaining children), or continue and return a list of `{item, ok, output|error}`. A sub-workflow is the same mechanism with N = 1. Nesting depth is capped at about 3. Child idempotency key: `parent_run:node:item_index`.
- **Fair scheduling:** per-workspace concurrency caps, or round-robin across tenants in the claim query, so one tenant can't starve the others.

## 8. Feature plan, borrowing from paid tools

**Tier 1 (the reliability story):**
- Replay from the failed step, reusing upstream outputs
- Per-node error edges, plus a workspace error workflow
- Durable waits: delay, wait until, wait for webhook or approval
- Polling triggers with deduplication
- Concurrency and throttle controls for each workflow
- Version history and rollback
- Observability: metrics, a trace per run with a span per step (OpenTelemetry), an audit log

**Tier 2:**
- Loops with an aggregator
- Sub-workflows
- Test mode / pinned data in the editor
- Per-workspace key-value store
- Workspace roles and shared credentials
- Usage metering page
- JSON import/export and templates

**Tier 3 / later:**
- LLM step, then an AI agent node (**after the main project is complete**)
- Digest/batching
- Git sync for workflows

**Skip:** OAuth integrations, a large integration catalogue, user code steps, tables and forms products.

## 9. Milestones

1. **Skeleton:** FastAPI, Alembic, docker-compose, CI with pytest + testcontainers. Workspaces, `workspace_id` on every table, and RLS from day one.
2. **Headless engine:** graph schema and validation (cycles, ports), creating runs, the queue, a worker, manual trigger, HTTP + transform steps, linear flows.
3. **Graph semantics:** parallel branches, joins, conditions, skip propagation, trigger rules, templating.
4. **Reliability:** leases and reaper, fencing, retry classification and backoff, dead-letter queue and replay, replay from the failed step, error edges, error workflow, intake idempotency, run timeouts. **Fault-injection test suite:** kill workers mid-step, flaky HTTP mocks, concurrent joins.
5. **Durable execution:** delays and waits, then loops and sub-workflows as child runs.
6. **Triggers, integrations and tenancy:** webhook, cron, polling triggers, encrypted credentials, Discord, email, SSRF guard, rate limits, quotas, fair scheduling, concurrency controls, demo-mode restrictions.
7. **UI:** React Flow editor, run history, per-step attempts and logs, test mode, usage page.
8. **Shipping:** observability, a load test (including a noisy-tenant test), design doc with trade-offs and where the guarantees stop, demo deploy, self-host docs.

**MVP = milestones 1–4 plus a minimal 7** (a JSON graph editor is acceptable until the visual editor exists). Milestone 5 is the difference between "solid" and "memorable."

## 10. Main risks

- **Scope creep:** keep to roughly 7–10 node types.
- **The UI eating your time** while you learn TypeScript (node configuration forms especially). Set a fixed time budget for it.
- **Concurrency bugs** (double execution, join races, lease expiry) that normal manual testing won't reveal. The fault-injection suite is the mitigation.
- **Security:**
  - SSRF in the HTTP step: block private IP ranges and metadata addresses, and check the IP again on each redirect.
  - Secrets leaking into logs or outputs.
  - Webhook abuse.
  - Tenant isolation bugs.
- **Free-tier limits:** idle services that sleep break cron and workers, and free databases have storage caps. Check current limits at deploy time.
- **Postgres queue throughput ceiling:** acceptable at this scale. Measure it and state it in the design doc.

## 11. Open questions (grilling agenda)

Suggested order: settle the state machines first, because most other answers depend on them.

1. **State machines:** every status and allowed transition for `runs` and `step_runs`, including `waiting`, `aggregating`, `skipped`, `dead`, `cancelled`. Who performs each transition, and in which transaction?
2. **Cancellation:** what happens to running steps, waiting steps and child runs? Is cancellation cooperative or forced?
3. **Replay semantics:** a new run or the same run? Which version: the original, or the current one? How are upstream outputs reused? Which idempotency keys does a replay use?
4. **Leases:** lease length, heartbeat interval, how long-running HTTP calls are handled, and whether reaper recovery counts as an attempt.
5. **Retry defaults:** concrete numbers, and the full table of error categories (per status code and exception type).
6. **Default trigger rules and join behaviour** after a condition, and with error edges.
7. **Graph JSON schema:** node and edge shape, ports, versioning of the schema itself, and the validation rules.
8. **Template / expression language:** JMESPath vs JSONata (maturity of the Python libraries), and template evaluation errors.
9. **Loop details:** default concurrency cap K, what happens when the item list is huge (cap? pagination?), how aggregated output fits the size limit.
10. **Polling triggers:** the deduplication key strategy, cursor vs seen-set, and how long seen keys are kept.
11. **Tenancy:** how RLS works with SQLAlchemy and connection pooling (`SET LOCAL`), the fair-scheduling algorithm, quota numbers for demo mode.
12. **Auth:** sessions vs JWT, API keys for webhooks, webhook signature verification.
13. **Secrets:** master key storage, how rotation works, redaction mechanism.
14. **Data retention:** pruning logs, attempts and outputs to stay under free database storage caps.
15. **Hosting the demo:** which free services, keeping the scheduler singleton alive on a host that sleeps, a combined process vs separate ones.
16. **Observability stack:** what's self-hosted in compose vs on a free cloud tier.
17. **Testing strategy:** unit vs integration (testcontainers), fault injection, concurrency tests, load tests.
18. **Repo structure and module boundaries:** engine kept separate from the API, a plugin interface for node types.
