# Engine design (lead-engineer decisions)

Binding design for the engine tickets (12, 13, 14, 19, 21, 23, 24, 26, 30, 48, 51…). Read with `docs/agents/conventions.md`, ADR-0001/0002/0003/0008 and the spec. Later tickets extend these tables with new columns; they don't redesign them.

## Packages
- `autoworkflows.runs` — run lifecycle shared by `api`, `triggers` and `engine`: run creation (and later Admission), graph loading helpers. It must not import `api`, `engine` or `triggers` (import-linter contract). It works on whatever connection it is given; callers decide the role (`aw_api` in a tenant transaction for API/triggers, `aw_engine` inside the engine).
- `autoworkflows.engine` — claim, transitions (complete/fail/suspend/propagate/finalize), worker runtime, scheduler loop, Jobs. Uses the `aw_engine` role only (BYPASSRLS). Executors that read tenant data use the `aw_api` engine with the Step's workspace set.
- `autoworkflows.domain` — pure logic: graph model, validation, trigger-rule evaluation, retry/backoff math, error classification.

## Tables

`workflow_versions` (tenant, immutable): `id`, `workspace_id`, `workflow_id` (composite FK to workflows), `version_no int` (1,2,3… per workflow; test versions get their own numbering space, see `kind`), `kind text CHECK IN ('published','test')`, `graph jsonb`, `content_hash text` (sha256 of canonical graph JSON + output expression), `output_expression text NULL`, `body_versions jsonb NOT NULL DEFAULT '{}'` (node_key → pinned version id, ADR-0009), `created_by uuid NULL`, `created_at`. `UNIQUE (workflow_id, kind, version_no)`. A trigger rejects every UPDATE (immutability). `workflows.active_version_id` gets a composite FK `(workspace_id, active_version_id) → workflow_versions (workspace_id, id)`.

`runs` (tenant):
- `id`, `workspace_id`, `workflow_id`, `workflow_version_id` (composite FKs)
- `status text CHECK IN ('queued','running','succeeded','failed','cancelled')`, `failure_reason text NULL` (`step_failed`, `timeout`, …)
- `trigger_kind text` (`manual`, `webhook`, `cron`, `poll`, `error_workflow`, `child`, `test`, `replay`, `rerun`), `trigger_payload jsonb NOT NULL`
- `idempotency_key text NULL`, `UNIQUE (workflow_id, idempotency_key)`
- `lineage_id uuid NOT NULL` (= own id for a fresh Run), `replay_of_run_id`, `rerun_of_run_id`, `parent_run_id`, `parent_step_id`, `item_index int`, `depth int NOT NULL DEFAULT 0` (all NULL-able, added by their tickets)
- `pending_steps int NOT NULL DEFAULT 0` (non-terminal Steps; the transaction taking it to 0 finalizes), `unhandled_failures int NOT NULL DEFAULT 0`
- `deadline_at timestamptz NOT NULL` (= created_at + workflow.run_timeout_s)
- `output jsonb NULL`, `created_at`, `started_at`, `finished_at`
- Index `(workspace_id, id DESC)`, `(workflow_id, status)`.

`step_runs` (tenant; **this is the queue**):
- `id`, `workspace_id`, `run_id` (composite FK, ON DELETE CASCADE)
- `node_key`, `node_type`, `type_version`; `UNIQUE (run_id, node_key)`
- `status text CHECK IN ('pending','queued','running','waiting','succeeded','failed','skipped','upstream_failed','cancelled')`
- `pending_deps int NOT NULL`, `edge_states jsonb NOT NULL DEFAULT '{}'` (incoming edge_id → `fired|skipped|upstream_failed`)
- `attempt int NOT NULL DEFAULT 0` (Attempts begun), `deferrals int NOT NULL DEFAULT 0`
- `available_at timestamptz NULL` (due time for `queued`, wake time for `waiting`)
- `lease_id uuid NULL`, `lease_expires_at timestamptz NULL`, `claimed_by text NULL`
- `input jsonb NULL` (scrubbed resolved config), `output jsonb NULL`, `error jsonb NULL` (`{error_class, message, attempt}`), `emitted_port text NULL`, `handled boolean NULL` (for failed Steps: true if routed through an Error edge)
- `state jsonb NULL` (node-private suspend state), `reused_from_step_id uuid NULL`
- `created_at`, `started_at`, `finished_at`, `updated_at`
- Partial indexes: `(available_at) WHERE status IN ('queued','waiting')`, `(lease_expires_at) WHERE status = 'running'`.

`step_attempts` (tenant): `id`, `workspace_id`, `step_id` (composite FK, cascade), `run_id`, `attempt_no`, `started_at`, `finished_at NULL`, `outcome text NULL` (`succeeded`, `failed`, `retry_scheduled`, `lease_expired`, `suspended`, `cancelled`, `timeout`), `error_class text NULL`, `message text NULL`. `UNIQUE (step_id, attempt_no)`.

## Run creation (`runs.create_run`)
One transaction, after locking the Workflow row FOR UPDATE: queued Runs ahead of it take free slots first (Admission, below). Then insert the Run (`status='running'`, `started_at=app_now()`, `deadline_at` = now + workflow.run_timeout_s), insert one `step_runs` row per Node with `pending_deps` = number of incoming edges; Root Steps (`pending_deps=0`) are `queued` with `available_at=app_now()`, others `pending`. `pending_steps` = number of Nodes. `SELECT pg_notify('step_ready', '')` in the same transaction. Validation runs again at Run creation.

**Admission (ticket 30, `runs/admission.py`).** If the Workflow has `max_concurrent_runs` and `running` Runs already fill it: `on_limit = queue` inserts the Run as one row with `status='queued'`, `started_at` and `deadline_at` NULL, `pending_steps = 0` and no Steps; `on_limit = drop` raises `ConcurrencyLimitReached` (API and webhook: 429 `concurrency_limit`) and creates nothing. Admission (`admit_queued`) takes the oldest queued Run (`ORDER BY id`) while a slot is free: it inserts that Run's Steps as creation does, sets it `running`, `started_at = app_now()`, `deadline_at = app_now() + run_timeout_s` and `pending_steps` = Node count, and notifies `step_ready`. Admission runs on Run creation, on finalization of any Run of the Workflow, and when the Workflow's cap is changed (PATCH).

## Claim (engine)
```sql
WITH c AS (
  SELECT id FROM step_runs
  WHERE status = 'queued' AND available_at <= app_now()
  ORDER BY available_at, id
  LIMIT 1
  FOR UPDATE SKIP LOCKED
)
UPDATE step_runs s
SET status = 'running', lease_id = :lease_id, claimed_by = :worker_id,
    lease_expires_at = app_now() + interval '30 seconds', updated_at = app_now()
FROM c WHERE s.id = c.id
RETURNING s.*;
```
Claiming does not take the Run lock (ADR-0002). Ticket 24 extends the WHERE with expired leases; ticket 48 with due `waiting` Steps; ticket 41 replaces the pick with fair LATERAL scheduling.

## Lock order
Any transaction touching a Run and its Steps locks the Run row first (completion, cancellation, timeouts, begin_attempt). Then, for Admission, the Workflow row, then queued Runs of that Workflow (each FOR UPDATE, after the Workflow lock). Order: Run → Workflow → queued Run. Run creation and a cap change lock the Workflow row only, so they never wait on a Run lock. A queued Run is never a finishing Run, so nothing locks it and then waits for a Workflow. The claim locks only the Step row (SKIP LOCKED) and never takes the Run lock. Across Runs: child → parent only (ADR-0002). Run events (`runs/events.py`) bump `runs.event_seq`, which takes the Run lock, so only write them where the Run is already locked or nothing else is held.

## Attempt begin
After the claim (and, from ticket 38, after the outbound rate-limit check), a short fenced transaction: `UPDATE step_runs SET attempt = attempt + 1, started_at = COALESCE(started_at, app_now()) WHERE id = :id AND lease_id = :lease_id RETURNING attempt` and insert the `step_attempts` row. The same transaction locks the Run row first and writes the Step's `running` Run event with the Attempt number. Templates are resolved before it so the resolved `input` is stored in it; then the executor is invoked.

## Completion transaction (fenced, ADR-0002)
1. `SELECT … FROM runs WHERE id = :run_id FOR UPDATE` — every Step transition takes the Run lock first.
2. `UPDATE step_runs SET status=…, output/error, emitted_port, lease_id = NULL, finished_at = app_now() WHERE id = :id AND lease_id = :lease_id AND status = 'running' RETURNING …`. Zero rows → fenced out: roll back, log, drop the result.
3. Close the `step_attempts` row.
4. Propagate (below). 5. Decrement `runs.pending_steps` by the number of Steps that became terminal; at 0, finalize: `status = 'failed', failure_reason='step_failed'` if `unhandled_failures > 0` else `succeeded`; `finished_at = app_now()`.
6. If any Step became `queued`: `pg_notify('step_ready', '')`.

## Propagation (edge states, ADR-0003)
For the finished source Step:
- emitted port P (success, or `error` for a handled failure): edges leaving P → `fired`, its other edges → `skipped`.
- Unhandled failure (failed, no Error edge) or the source became `skipped`/`upstream_failed` itself: Skipped → all outgoing `skipped`; Upstream failed/Unhandled failure → all outgoing `upstream_failed`.
- For each outgoing edge: `UPDATE step_runs SET edge_states = edge_states || jsonb_build_object(:edge_id, :state), pending_deps = pending_deps - 1 WHERE run_id = … AND node_key = :to RETURNING pending_deps, edge_states`. At `pending_deps = 0`, evaluate the target's trigger rule (domain, pure) over `edge_states` → `queued` (with `available_at = app_now()`), `skipped` or `upstream_failed`. Skipped/Upstream failed Steps are terminal and propagate in turn (iteratively, same transaction).
- Trigger rules (domain): `none_failed_min_one_success` (default): any upstream_failed → upstream_failed; else ≥1 fired → queued; else skipped. `all_success`: all fired → queued; any upstream_failed → upstream_failed; else skipped. `all_done`: always queued. `one_success`: ≥1 fired → queued; else if any upstream_failed → upstream_failed; else skipped.
- A failed Step increments `runs.unhandled_failures` unless handled.

## Worker runtime
`engine.worker.Worker(engine_engine, api_engine, registry, worker_id, concurrency)`; `run_forever()` loops: claim while below concurrency → execute each Step in a task → completion transaction. LISTEN `step_ready` on a dedicated asyncpg connection; when idle, wait for a notification or min(next `available_at`, 5 s). The harness's `run_until_idle()` uses the same claim/execute/complete code in-process, sequentially, until nothing is claimable (later also draining Jobs and running scheduler ticks).

## Node SDK
`nodes.sdk`: `Complete(output, port="main")`, `Fail(error_class, message, retryable)`, `Suspend(wake_at_s=None, resume_token=None, spawn_children=None, state=None)`; `StepContext` (protocol): `run_id`, `step_id`, `workspace_id`, `node_key`, `attempt`, `idempotency_key` (`f"{lineage_id}:{node_key}"`), `resume` (None or `{reason, payload}`), `log` (→ Run events from ticket 14), `http` (SSRF-guarded client from ticket 16), `credentials` (ticket 32), `side_effect(key)` (ticket 39). Executors never touch the database or the clock. The engine resolves Templates in config before `execute(ctx, config)` and passes a validated `Config` instance.
