# Engine design (lead-engineer decisions)

Binding design for the engine tickets (12, 13, 14, 19, 21, 23, 24, 26, 30, 48, 51…). Read with `docs/agents/conventions.md`, ADR-0001/0002/0003/0008 and the spec. Later tickets extend these tables with new columns; they don't redesign them.

## Packages
- `autoworkflows.runs` — run lifecycle shared by `api`, `triggers` and `engine`: run creation (and later Admission), graph loading helpers. It must not import `api`, `engine` or `triggers` (import-linter contract). It works on whatever connection it is given; callers decide the role (`aw_api` in a tenant transaction for the API and webhook intake, `aw_engine` inside the engine). Cron and poll Triggers (tickets 36, 54) are driven by the scheduler loop, so they run as `aw_engine` and set `workspace_id` explicitly on what they write.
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
- `deadline_at timestamptz NULL` (= started_at + workflow.run_timeout_s, set when the Run starts or is admitted; NULL while queued, ticket 27)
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
One transaction, after locking the Workflow row FOR NO KEY UPDATE (every Workflow lock uses this mode, so foreign-key checks from rows that reference the Workflow, which take KEY SHARE, never conflict with it): queued Runs ahead of it take free slots first (Admission, below). Then insert the Run (`status='running'`, `started_at=app_now()`, `deadline_at` = now + workflow.run_timeout_s), insert one `step_runs` row per Node with `pending_deps` = number of incoming edges; Root Steps (`pending_deps=0`) are `queued` with `available_at=app_now()`, others `pending`. `pending_steps` = number of Nodes. `SELECT pg_notify('step_ready', '')` in the same transaction. Validation runs again at Run creation.

**Admission (ticket 30, `runs/admission.py`).** If the Workflow has `max_concurrent_runs` and `running` Runs already fill it: `on_limit = queue` inserts the Run as one row with `status='queued'`, `started_at` and `deadline_at` NULL, `pending_steps = 0` and no Steps; `on_limit = drop` raises `ConcurrencyLimitReached` (API and webhook: 429 `concurrency_limit`) and creates nothing. Admission (`admit_queued`) takes the oldest queued Run (`ORDER BY id`, `FOR UPDATE SKIP LOCKED`) while a slot is free. Only a Run being cancelled holds a queued Run's lock (all admitters hold the Workflow lock), so a skipped Run is about to leave the queue anyway: it inserts that Run's Steps as creation does, sets it `running`, `started_at = app_now()`, `deadline_at = app_now() + run_timeout_s` and `pending_steps` = Node count, and notifies `step_ready`. Admission runs on Run creation, on finalization of any Run of the Workflow, and when the Workflow's cap is changed (PATCH).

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
Claiming does not take the Run lock (ADR-0002). Ticket 24 extended the WHERE with running Steps whose lease has expired (`lease_expires_at <= app_now()`, so the claim also recovers crashed workers). Ticket 48 added due `waiting` Steps (`status = 'waiting' AND available_at <= app_now()`): the claim sets `resume = {reason: timer, payload: null}` on them (see "Suspend and resume"). Ticket 41 replaces the pick with the fair claim in "Fair scheduling" below (the code is `_CLAIM_SQL` in `engine/queue.py`, the SQL above is the original pick). The lease length is `LEASE_S` (30 s) in `engine/queue.py`.

## Fair scheduling (ticket 41)
- **Round-robin, one Step per claim.** Each claim returns one Step. It comes from the Workspace least recently claimed (`last_claimed_at NULLS FIRST`, then id). Within the Workspace it is the oldest due Step, or a lapsed `running` Step. The pick is a LATERAL per Workspace with `FOR UPDATE SKIP LOCKED`, in the shape spiked in `docs/agents/spike-lateral-skip-locked.md`: a sorted MATERIALIZED Workspace CTE, never a plain ORDER BY above the LATERAL (that locks one Step per Workspace).
- **Cap.** A new Step may start only in a Workspace with `running_steps < max_running_steps` (default 3, a column so tests can vary it). The claim updates the Workspace row with the cap re-checked under its lock, so check and increment are one step. The API role has no UPDATE on `max_running_steps`, `running_steps` or `last_claimed_at` (migration 0033).
- **The counter rule.** `running_steps` counts the Workspace's Steps that are `running`. A claim from `queued` or `waiting` takes a slot. **A recovery of a lapsed `running` Step takes none**: it already holds its slot, and a capped Workspace must still recover it. A recovery is eligible whatever the cap, so a crashed Step never blocks its Workspace.
- **Every exit from `running` gives the slot back exactly once:** complete (succeeded or failed, including a recovered Step whose budget is spent, completed as `lease_expired`), a retry scheduled (`queued`), a Suspend (`waiting`), Child Runs spawned (`waiting`), a rate-limit deferral (`queued`). Each is a fenced update, so a lost lease gives nothing back. Each release is the last lock-taking write of its transaction (`infra/workspace_slots.py`).
- **Ending a Run from the API.** `runs/end.py` cancels the Run's Steps in the API's transaction, and the API role may not write the Workspace row. It sets `pending_slot_release` on the Steps that were running. `engine/fairness.py` releases them on the next scheduler tick (about a second) and clears the flag in the same statement, so each is released once.
- **Drift.** Once a minute of the database clock, the scheduler tick recounts every Workspace from its Steps that are `running` or flagged for release (a lapsed lease still holds its slot). The minute is claimed with a `jobs` row keyed by the minute (`fair_drift:…`), in the same transaction as the recount, so exactly one worker recounts a minute and no Job queue sits in the way. Counting the flagged Steps keeps the recount and the release from subtracting one Step twice.
- **Lock order.** Run → Workspace → Step for every transaction that ends Steps (the Workspace slot update last). The claim takes a Step (SKIP LOCKED, never waits) and then the Workspace row (waits at most for another claim's update or a completion's last write). Nothing holding a Workspace row waits on a Step, so there is no cycle.
- **Indexes.** `step_runs (workspace_id, available_at)` WHERE queued or waiting, and `(workspace_id, lease_expires_at)` WHERE running, so each probe is an index lookup.

## Lock order

## Lock order
Any transaction touching a Run and its Steps locks the Run row first (completion, cancellation, timeouts, begin_attempt). Then, for Admission, the Workflow row, then queued Runs of that Workflow (each FOR UPDATE, after the Workflow lock). Order: Run → Workflow → queued Run. Run creation and a cap change lock the Workflow row only, so they never wait on a Run lock. A queued Run is never a finishing Run, so nothing locks it and then waits for a Workflow. The claim locks only Step rows (SKIP LOCKED) and the Workspace row it charges (ticket 41), and never takes the Run lock. Across Runs: child → parent only (ADR-0002). Cancellation fans out downward without inverting that order (ticket 53): ending a Run (`runs/end.py`, any status) enqueues one `cancel_run` Job per open Child Run, in its own transaction, and never locks a Child. Each Job (`engine/cancel_run.py`) takes only its child's Run lock and ends it through `end_run`, which enqueues the grandchildren's Jobs in turn. A Child that finishes after its parent ended finds the parent Step terminal (or the parent Run ended) under the parent lock and does nothing. Run events (`runs/events.py`) bump `runs.event_seq`, which takes the Run lock, so only write them where the Run is already locked or nothing else is held.

**Run → Workflow (any).** A finalizing Root Run that failed (ticket 29, `runs/error_workflow.py`, called from `complete_step`) takes, in order: its Run lock, its own Workflow lock (admission), then the Workspace's error Workflow lock, to start an error Run there. An error Run never fires another error Run, so nothing holding the error Workflow lock waits for another Workflow lock. The order therefore has no cycle even when a Workflow is the error Workflow of another. A refusal by a quota or the concurrency limit is caught in a savepoint and logged on the failed Run.

## Attempt begin
After the claim (and, from ticket 38, after the outbound rate-limit check), a short fenced transaction (`engine/queue.py` `begin_attempt`): lock the Run row, read the Step's counter under its lease (fenced: no row means the lease is gone), then close any dangling `step_attempts` row for that counter as `lease_expired` (an Attempt that began and never completed). If the Step has used up its retry budget (`failed_attempts` ≥ `max_attempts`, see "Suspend and resume" for what spends it), nothing more begins: the caller completes the Step as `Fail("lease_expired")` (so an Error edge can take it, or it is unhandled). Otherwise `UPDATE step_runs SET attempt = attempt + 1, ... WHERE id = :id AND lease_id = :lease_id`, insert the `step_attempts` row, and write the Step's `running` Run event with the Attempt number. Templates are resolved before it so the resolved `input` is stored in it; then the executor is invoked.

**Recovery decisions (ticket 24).**
- The claim takes no Run lock. Recovery happens in `begin_attempt`, which already locks the Run first, so the order is Run → Step, as everywhere else.
- A claim that crashed after the claim but before any Attempt began (failpoint `after_claim`) has no dangling row and spends no retry budget. The recovered Step runs as its first Attempt.
- A lapsed lease that did begin an Attempt counts as one: its row closes as `lease_expired`, and the budget decides between re-running now and failing.
- Attempt outcomes: `timeout` and `lease_expired` are written as the outcome of the Attempt they end, even when a retry follows (`_attempt_outcome` in `engine/transitions.py`). Otherwise the outcome is `retry_scheduled`, `failed` or `succeeded`.
- A dangling Attempt whose Step was deferred by the rate limit stays open until the next `begin_attempt` closes it. Deferral does not touch attempt rows.
- The recovering worker exports the closed Attempt as a span (`outcome=lease_expired`) after its commit, so the trace shows it (tracing-spike "Limits").

## Outbound rate limits and Deferral (ticket 38)
- A Node type may declare `rate_limit: (capacity, per_seconds)` and `rate_limit_key(config) -> str | None` (`nodes/sdk.py`). The key names a token bucket within the Workspace. The HTTP Node's key is `http:{host}` with 30 tokens per 60 s, the spec's outbound HTTP number. Node types without a `rate_limit` draw on no bucket.
- Buckets are `rate_limit_buckets` rows (tenant, migration 0018). `infra/rate_limits.take_token` is one upsert: `ON CONFLICT … DO UPDATE … WHERE` refills `least(capacity, tokens + rate × elapsed)` from `app_now()` and `updated_at`, and debits one token only when at least one is there. A denied take writes nothing, so the refill stays a closed form of the last grant. A denied take then reads the seconds until one whole token is available.
- The worker checks the bucket after the claim and after `_prepare`, and before `begin_attempt`. A Step that fails before execute (unknown type, bad config) makes no outbound request and draws nothing.
- An empty bucket defers the Step (`queue.defer_step`). Under the Run lock, fenced on `lease_id`, the Step goes back to `queued` with `available_at = app_now() + wait`, `lease_id` cleared and `deferrals = deferrals + 1`. Its `attempt` counter, its `step_attempts` rows and its retry budget are unchanged. The Run gets a `step_status` event with `status: queued, deferred: true`. `pending_steps` does not change, and no `step_ready` is sent (the worker sleeps until `available_at`). A Step claimed after its lease expired keeps its lapsed Attempt row open until its next `begin_attempt` closes it as `lease_expired`, as it would have.
- Webhook intake has its own bucket per Trigger, `webhook:{trigger_id}` with 60 tokens per 60 s. It is checked after the Trigger is found and before the body is read or HMAC is verified. An empty bucket answers 429 `rate_limited` with `Retry-After` in whole seconds (at least 1). A refused delivery takes no token and creates no Run and no idempotency record.
- Steps list (`GET /runs/{id}/steps`) shows `deferrals`.

## Suspend and resume (ticket 48)
- **Suspend.** An executor returns `Suspend(wake_at_s=N, state=...)`. In the completion transaction (Run lock first, fenced on the lease), the Step goes to `waiting` with `available_at = app_now() + N s`, its lease cleared, `state` stored and `resume` cleared. Its Attempt closes as `suspended`, and a `step_status` event with `status: waiting` is written. `pending_steps` and the Edge states do not change, so nothing propagates and the Run stays `running`. `wake_at_s = None` with no token, a wake time outside 0..30 days, or a resume token or child Runs (later tickets) fail the Step fatally (`invalid_suspend`, `unsupported_suspend`).
- **Timer resume.** The claim picks a `waiting` Step whose `available_at` has passed, like a queued one, and sets `resume = {reason: "timer", payload: null}` in the same UPDATE. The executor is called again with `ctx.resume` set to that and `ctx.state` set to the stored state. `resume` stays set until the Step leaves the resumed phase: it completes, fails for good, or suspends again. So a lapsed lease or a retry during the resumed phase still hands the executor its resume. `waiting` Steps count in `_NEXT_DUE_SQL`, so an idle worker wakes for them.
- **Retry budget.** Only failure Attempts spend `max_attempts`: `retry_scheduled`, `failed`, `timeout` and `lease_expired` (`queue.BUDGET_OUTCOMES`, `failed_attempts`). A `succeeded` or `suspended` Attempt does not, so a resume is free. A Step that never suspends has the same count as before: every Attempt but the last. A lapsed resumed Attempt is a `lease_expired` Attempt, so it counts, and the budget decides whether its recovery runs.
- **Cancellation.** Waiting is non-terminal. Run cancellation (ticket 26) moves a `waiting` Step to `cancelled` like any other non-terminal Step.
- Migration `0024_suspend` adds only `step_runs.resume`. `waiting`, `available_at`, `state` and the `suspended` outcome already existed.

## Wait tokens (ticket 49)
- **Token.** A Suspend with `resume_token=True` asks the engine for a one-time token (`domain/resume_tokens.py`: 32 random bytes, base64url). The engine generates it in `run_claimed_step`, not the executor. The Step stores `resume_token_hash` (sha256 hex, UNIQUE), so the raw token is kept nowhere in the database except sealed inside the resume URL.
- **Resume URL.** `{public_base_url}/hooks/resume/{token}` is sealed with the keyring (AES-GCM, AAD `wait-resume-url:{workspace}:{step}`) in `resume_url_*` columns. While the Step is `waiting`, the engine opens it into `steps.<key>.resume_url` for Steps that run meanwhile (`domain/expression_data.py`). Completion, resume and timer claim leave the URL sealed only while waiting, and completion clears it.
- **Timeout is optional.** A token with no `wake_at_s` leaves `available_at` NULL, so the claim never picks the Step by timer. Only the resume wakes it. A Run's own deadline still ends it.
- **Resume** (`triggers/resume.py`, `POST /hooks/resume/{token}`). Lookup by hash through the SELECT-only `resume_token_lookup` policy (keyed on `app.resume_token_hash`, migration 0027), then one tenant transaction: lock the Run, then the Step. A used token is 409 `already_resumed`, a Step that left `waiting` is 409 `not_waiting`, an unknown hash is 404. The Step is queued with `resume = {reason: "webhook", payload: body}` and `resume_token_used_at` set. The body is at most 1 MiB (413).
- **Timer.** The claim sets `resume = {reason: "timer"}`, and the Wait Node fails as `wait_timeout` (non-retryable), so an Error edge can take it.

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
`nodes.sdk`: `Complete(output, port="main")`, `Fail(error_class, message, retryable)`, `Suspend(wake_at_s=None, resume_token=None, spawn_children=None, state=None)`; `StepContext` (protocol): `run_id`, `step_id`, `workspace_id`, `node_key`, `attempt`, `idempotency_key` (`f"{lineage_id}:{node_key}"`), `resume` (None, or `{reason: "timer", payload: null}` once a timer wake claimed the Step; see "Suspend and resume"), `state` (what the suspending call stored, ticket 48), `log` (→ Run events from ticket 14), `http` (SSRF-guarded client from ticket 16), `credentials` (ticket 32), `side_effect(key)` (ticket 39). Executors never touch the database or the clock. The engine resolves Templates in config before `execute(ctx, config)` and passes a validated `Config` instance.

## Child Runs and Body Workflows (ticket 51, ADR-0009)
- **Pinning.** Publish and test Versions resolve each Body Workflow reference to its active version (`api/bodies.py`) and store `body_versions` (node_key → version id). Cycles, depth over 3 body levels, archived, unpublished and missing references are refused with 422 `graph_invalid`. Runs read the pins and never resolve again.
- **Spawn.** A Suspend with `spawn_children` (`[{item, index, input}]`) has no timer and no token. In the parent's completion transaction, under the parent Run lock: the Step goes `waiting` with `available_at` NULL, then `runs/children.py` creates each Child Run on the pinned version (`trigger_kind child`, `parent_run_id`, `parent_step_id`, `item_index`, `depth + 1`, deadline = least(body timeout, parent deadline)). A refused creation rolls back to a savepoint and fails the Step as `child_refused`.
- **Wake.** A finalizing Child Run (complete_step or end_run) takes the parent Run lock, then the parent Step, and when no sibling is open it queues the Step with `resume = {reason: children_done, payload: {results}}`. This runs before the child's own Workflow admission.
- **Lock order.** Child Run → parent Run → Workflow. Parent → Body Workflow (creation) is safe because nothing holds a Workflow while waiting for a Run lock.
- **Output.** A Run's `output` is its Workflow's output Expression over {trigger, steps}, set at finalize on success. A failing Expression fails the Run as `output_failed`.
- **Limits.** Child Runs skip the Runs-per-day count and the concurrency cap. Their Steps count toward Steps per day at each Step's first Attempt.

## Leases, heartbeat and timeouts (ticket 24)

**Heartbeat.** While an executor runs, a per-Step task (`engine/heartbeat.py`) renews the lease: `lease_expires_at = app_now() + 30 s`, every 10 s, first one interval after the Attempt starts. A renewal is `UPDATE step_runs ... WHERE id = :id AND lease_id = :lease AND status = 'running'`. It touches only the Step row and **does not take the Run lock**, so a renewal never waits for a completion's Run lock. A renewal and a completion of the same Step can still queue on that Step's row lock, for the length of one short UPDATE. The zero-row renewal means the lease was recovered: the executor is cancelled and its result is dropped (`engine/runtime.py` `_with_lease`). A renewal that fails for another reason is logged and retried at the next interval.

**Lock order, updated.** Run → Workflow → queued Run, as before. The claim and the heartbeat lock only the Step row (the claim with SKIP LOCKED). Neither takes the Run lock.

**Execution timeout.** `NodeSpec.timeout_s` (graph field, 1 to 300 s, default 30 s when unset) bounds the executor with `asyncio.timeout`. A timeout becomes `Fail("timeout", retryable=True)`, and its Attempt closes as `timeout`. The timeout is in real time (the event loop's clock), not database time: a test that needs it waits one real second.

**Fencing.** A late completion from a lapsed lease changes nothing: `complete_step` updates the Step on `lease_id` and zero rows means fenced. Retry scheduling is fenced the same way.

**Failpoints (`infra/failpoints.py`).** `failpoint(name)` is inert unless `FAILPOINTS` arms the name: `name=kill` or `name=kill@N` (the Nth hit). `kill` sends SIGKILL to the process. Names: `after_claim`, `after_begin_attempt`, `after_executor_before_commit`, `mid_completion_tx` (inside the completion transaction, before commit), `before_heartbeat`.

**Guarantees and their tests.**
- A worker killed at any failpoint: each Step commits exactly once and every Run finalizes. `tests/faults/test_crash_recovery.py` (seam B, real SIGKILLed subprocesses, parametrised over the failpoints).
- Recovery with no attempts left fails the Step as `lease_expired`, and an Error edge takes it. `tests/engine/test_leases.py`.
- A late completion from a recovered lease is fenced out. `tests/engine/test_leases.py::test_a_completion_from_a_lapsed_lease_is_fenced_out`.
- A heartbeat keeps a slow executor's lease alive. `tests/engine/test_leases.py::test_a_heartbeat_renews_the_lease_so_a_slow_executor_is_not_recovered`.
- Timeouts are retryable and close their Attempt as `timeout`. `tests/engine/test_leases.py`.
- Four workers, 20 parallel branches merging into one Node: the merge has one Attempt per Run. `tests/faults/test_concurrency.py` (25 Runs per batch, not 200, to stay within the test time budget; 200 Runs took about 160 s here).
- A lapsed Attempt is exported as a `lease_expired` span. `tests/engine/test_tracing.py`.
- Cancelling a parent, or its timeout, cancels its Child Runs and grandchildren through `cancel_run` Jobs; a child the scheduler cannot lock is still ended by its Job. `tests/engine/test_cascading_cancel.py`.
- At most `max_running_steps` Steps of a Workspace run at once, and a recovered lease keeps the one slot it holds. `tests/engine/test_fair_scheduling.py::test_a_workspace_never_runs_more_than_its_cap_of_steps` and `::test_a_recovered_lease_keeps_the_one_slot_it_already_holds`.
- A quiet Workspace's five Steps finish within 10 claim rounds behind a flood of 200 Steps, so the flood does not starve it. `tests/engine/test_fair_scheduling.py::test_a_quiet_workspace_is_claimed_within_a_bounded_number_of_rounds`.
- Every exit from `running` gives its slot back exactly once, including a Run cancelled through the API while its Step ran. `tests/engine/test_fair_scheduling.py::test_every_exit_from_running_gives_its_slot_back_exactly_once`.
- The running-slot counters are recounted once a minute, and not within the minute. `tests/engine/test_fair_scheduling.py::test_the_scheduler_recounts_the_slots_once_a_minute`.
- The API role cannot raise `max_running_steps` or move the counters. `tests/engine/test_fair_scheduling.py::test_the_api_role_cannot_raise_the_cap_or_move_the_counters`.
- Four workers over three Workspaces claim each Step once, and the counters end at zero. `tests/faults/test_fair_concurrency.py`.
- The LATERAL pick locks one Step row per pick, and concurrent picks never share a Step. `tests/engine/test_lateral_skip_locked.py` (the spike; the naive shape is an `xfail`).
- A Child Run that finishes after its parent was cancelled changes nothing and does not error. `tests/engine/test_cascading_cancel.py::test_a_child_that_finishes_after_its_parent_was_cancelled_changes_nothing`.
- Cancels racing child completions, on four workers over 12 Runs: no deadlock, no failed Job, no logged error, each parent Sub-workflow Step written once. `tests/faults/test_cancel_cascade_concurrency.py` (seam B).
- On shutdown a worker claims nothing more, waits `shutdown_grace_s` for running Steps, then abandons the rest without a completion so their leases lapse and another worker recovers them. `tests/engine/test_graceful_shutdown.py` and `tests/faults/test_graceful_shutdown.py` (seam B, a SIGTERMed subprocess).

