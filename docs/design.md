# AutoWorkflows design doc

Status: describes the code as built. The project runs locally, on one machine ([ADR-0010](adr/0010-local-only-no-deployment.md)); a hosted preview for looking at the UI runs on Cloudflare Pages, Render and Neon ([ADR-0016](adr/0016-hosted-preview-pages-render-neon.md)). There are no accounts: one fixed local owner works in one hidden Workspace ([ADR-0012](adr/0012-no-accounts-single-local-owner.md)). ADR-0010 lists what was removed, kept or changed from the earlier hosted-demo plan.

The spec is `.scratch/workflow-engine/spec.md`. Where the code differs from it, this doc describes the code and says so. Vocabulary follows [GLOSSARY.md](../GLOSSARY.md). Decisions are in [docs/adr/](adr/). Where the lead engineer's engine design and the code disagree, the code is stated here and the difference is listed in section 10.

Reading path: sections 1 and 2 give the shape, 4 to 6 the mechanisms, 7 where the guarantees stop, and 11 what changes at 100× load.

## 1. Problem and Airflow mapping

People who automate across web services (webhooks, schedules, HTTP APIs, chat and AI providers, Google Sheets, email, IMAP mailboxes) need Workflows that do not silently drop or duplicate work when something crashes or a provider fails, that show what happened in each Step, and that can be replayed from the point of failure. AutoWorkflows is an engine that provides this, and it runs on one machine. It runs on Postgres alone: the queue, the leases and the clock are all in the database ([ADR-0001](adr/0001-postgres-is-the-queue.md), [ADR-0008](adr/0008-database-owns-the-clock.md)). It starts with `docker compose up` ([ADR-0010](adr/0010-local-only-no-deployment.md)). It was first designed as a public hosted demo. That plan's accounts, quotas and shared-host limits have been removed or relaxed. The database still has Workspaces and row-level security, with one Workspace in use ([ADR-0005](adr/0005-rls-two-roles.md), [ADR-0012](adr/0012-no-accounts-single-local-owner.md)).

The concepts map onto Airflow's, which the author uses as the reference point:

| Airflow | AutoWorkflows | Where the analogy breaks |
|---|---|---|
| DAG | Workflow Version | A Version is immutable. Publish creates a new one, and a Run always uses one. An Airflow DAG is code that the scheduler re-parses. Body Workflows are pinned at publish ([ADR-0009](adr/0009-child-versions-pinned-at-publish.md)). |
| DAG run | Run | A Run has an explicit lifecycle (`queued`, `running`, then finished). A queued Run waits for Admission under `max_concurrent_runs`. |
| Task instance | Step | A Step is one Node in one Run. It is the row the queue holds (`step_runs`). |
| Try number | Attempt | An Attempt begins when the executor is invoked. A Deferral (rate limit) begins none. A suspended Attempt (Delay, Wait) spends no retry budget. A lapsed lease spends one. |
| Trigger rules | `trigger_rule` per Node | Evaluated over Edge states (`fired`, `skipped`, `upstream_failed`), not over upstream Step statuses. The default is `none_failed_min_one_success`, not `all_success` ([ADR-0003](adr/0003-trigger-rules-over-edge-states.md)). A merge after a Condition runs when one branch fired. |
| XCom | Step output | There is no side channel. A Step's output (at most 256 KB) is read only through an explicit reference, `steps.<key>.output`, and only from ancestor Steps. |
| `catchup=False` | Cron coalescing | A cron Trigger that is behind fires once, for the most recent missed time, if that time is within a 1-hour `misfire_grace`. Older missed times are skipped and logged. There is no backfill of each interval. |
| `max_active_runs` | `max_concurrent_runs` with `on_limit: queue \| drop` | Per Workflow. The engine has no other cap on running Steps: a claim takes the oldest due Step. |
| Scheduler (singleton) | The scheduler loop runs in every worker | There is no singleton ([ADR-0004](adr/0004-no-scheduler-singleton.md)). Concurrent loops are safe because each row is taken with `FOR UPDATE SKIP LOCKED` and each action has a unique key. |

Beyond the table, the differences that matter in practice:

- **Failure is routed, not propagated.** A failed Step fails its Run only when no Error edge handles it (an Unhandled failure). There is no fail-fast: independent branches run to completion first.
- **Skipped and upstream failed are different outcomes.** A Step skipped by an untaken branch and a Step whose input failed are recorded differently, so the timeline says why a Step did not run.
- **Replay is not a clear.** A Replay copies the outputs of Steps upstream of the replay point into a new Run and executes the rest. A Re-run is a fresh Run on the current active version and reuses nothing.

## 2. Architecture

### 2.1 Process model

- **One image.** The Dockerfile's `CMD` runs `alembic upgrade head`, then uvicorn on `$PORT` (`Dockerfile`, [docs/local.md](local.md)). `AW_ROLE` selects the process's role:
  - `all` (the value compose uses): uvicorn runs one process. The API, the worker loop and the scheduler loop share one event loop (`src/autoworkflows/main.py`).
  - `api`: HTTP only.
  - `worker`: background loops only, with no HTTP routes.
- **Same origin.** FastAPI serves the built React app from `frontend/dist`, on the same origin as `/api`, `/hooks` and the SSE streams ([ADR-0006](adr/0006-spa-served-same-origin.md)).
- **Connections.** In `all` there are two SQLAlchemy engines, each with `pool_size=10` and `max_overflow=10` (`infra/db.py`). One is `aw_api`, for the request path and for executors that read tenant data. The other is `aw_engine`, for the queue and the scheduler. In addition, the worker holds one LISTEN connection for `step_ready`, and the API holds one for `run_events`, opened when the first stream starts. Each engine can open up to 20 connections under load, so an `all` process can hold up to 40 pooled connections plus the LISTEN connections. Postgres in compose runs with its defaults ([docs/local.md](local.md)). The spec's budget says "a pool of at most 5 plus 1 LISTEN", which does not match the code (section 10).
- **Threads.** Expression evaluation runs in a thread pool of Python's default size, so it never blocks the event loop (`infra/expressions.py`).
- **Worker.** `Worker.run_forever` keeps up to `WORKER_CONCURRENCY` Steps in flight (default 16, `engine/worker.py`). The scheduler tick runs once a second beside it (`SCHEDULER_INTERVAL_S = 1.0`).
- **Shutdown.** SIGTERM sets the stop flag at once (`infra/shutdown.py`). The worker then claims nothing more and waits `SHUTDOWN_GRACE_S` (default 25 s) for running Steps. Steps still running at the deadline are abandoned without a write, so their leases lapse and another worker recovers them. Whatever stops the process (`docker compose stop` waits 10 s by default) must wait longer than the grace for the drain to finish; otherwise the leases recover the Steps (section 6.8).

### 2.2 Modules and import rules

| Package | Responsibility | May not import |
|---|---|---|
| `domain` | Pure logic: graph model, validation, Edge-state and trigger-rule evaluation, retry math, error classes, cron, Template and Expression helpers. | Anything else in the project |
| `runs` | Run lifecycle shared by API, triggers and engine: creation, Admission, `end_run`, Child Runs, Approvals, Replay, the error workflow | `api`, `engine`, `triggers` |
| `engine` | Claim, Step transitions, the worker runtime, the scheduler loop, Jobs, heartbeat, retention, key rotation | `api` |
| `nodes` | The 10 Node types, the registry and the Node SDK (`nodes/sdk.py`) | `api`, `engine`, `triggers`, `infra` |
| `triggers` | Webhook intake and HMAC, resume URLs, cron, polling | `api`, `engine` |
| `api` | FastAPI routers, SSE, the Host and CSRF guards, RFC 9457 problems, starter Workflows, and the export and import of Workflows. Uses `aw_api`. | `engine` |
| `infra` | Database engines, the keyring and AES-GCM, the SSRF-guarded HTTP client, rate limits, settings, Expressions, telemetry and metrics, failpoints | (none enforced) |
| `ops` | Operator checks, such as key status by version | |
| `migrations` | Alembic revisions `0001` to `0037` and the RLS helpers | |
| `main.py` | Composition root. The only module that imports both `api` and `engine`. | |

`pyproject.toml` declares five import-linter contracts, which CI runs (`uv run lint-imports`). All five were kept on 2026-12-06:

1. `domain` imports nothing else from the project.
2. `api` and `engine` are independent of each other.
3. `nodes` depend only on `domain` and the SDK.
4. `runs` imports none of `api`, `engine` or `triggers`.
5. `triggers` may not import `api` or `engine`.

The frontend is React with TypeScript, Vite, TanStack Query, React Flow, react-jsonschema-form and Biome. Its API types are generated from the OpenAPI schema, and CI fails if they are stale (`tests/test_openapi_fresh.py`).

## 3. Data model

### 3.1 Tables

| Group | Tables | What they hold |
|---|---|---|
| Tenancy and audit | `workspaces`, `audit_log` | Workspace root and settings (`error_workflow_id`). Audit rows, written in the same transaction as the change, with `actor` `local`. |
| Workflows | `workflows`, `workflow_versions`, `triggers`, `poll_seen_keys` | The mutable Workflow with its Draft and `active_version_id`. Immutable Versions (`kind` `published` or `test`, the graph, `body_versions`). Triggers (webhook, cron, poll), with webhook tokens and cron or poll state. Seen keys for polling. |
| Runs | `runs`, `step_runs`, `step_attempts`, `run_events`, `approvals` | Runs (status, `pending_steps`, `unhandled_failures`, `deadline_at`, lineage columns). Steps: `step_runs` is the queue (lease, `available_at`, edge states, output). One row per Attempt. The append-only timeline and SSE source. Approval decisions. |
| Engine and system | `jobs`, `rate_limit_buckets`, `side_effects`, `credentials`, `crypto_canary` | System Jobs. Outbound token buckets. Side-effect records written before a send. Encrypted credentials, including `smtp` Credentials. The canary row that checks the keyring. |

Notes:

- `workflow_versions` rejects UPDATE through a trigger (`0009_workflow_versions.py`). `run_events` is append-only through a trigger (`0012_run_events.py`). `test_run_events_are_append_only` checks the second.
- `runs` has a CHECK that a Run is `queued` or `cancelled`, or has a `deadline_at` (`infra/schema.py`). A queued Run has no deadline until Admission (section 4.3).
- Time columns default to `app_now()`. `audit_log.actor` and `approvals.decided_by` are text, and hold `local`. Migration `0036_local_mode` dropped the identity columns, and `0037_remove_hosted_limits` dropped the fair-scheduling columns. The `aw_api` role may update only `name`, `settings` and `error_workflow_id` on `workspaces`.

### 3.2 Row-level security and roles

- Every tenant table has a `workspace_id NOT NULL` column, `UNIQUE (workspace_id, id)`, RLS enabled and forced, and a `tenant_isolation` policy on `workspace_id = current_setting('app.workspace_id', true)` (`migrations/helpers.py`). A missing setting makes the comparison NULL, so no row matches: the check fails closed.
- Request transactions set the tenant with `set_config('app.workspace_id', $1, true)` (`infra/tenancy.py`). The setting is transaction-local, so it is safe behind a transaction-mode pooler.
- Two roles, neither of which owns the tables ([ADR-0005](adr/0005-rls-two-roles.md)):
  - `aw_api`: `NOBYPASSRLS`. Used by request handlers, webhook intake, and executors that read credentials.
  - `aw_engine`: `BYPASSRLS`. Used by the engine package (queue, transitions, scheduler, Jobs), and by the cron and polling Triggers, which the scheduler loop fires. Those set `workspace_id` explicitly on every row they write. Isolation on this path depends on application code and tests, not on RLS (section 8.1).
- Every foreign key between tenant tables is composite: `(workspace_id, x_id) REFERENCES x (workspace_id, id)`. RLS stops a read across tenants, but not a reference, so this is what stops one.

**Pre-tenant lookups.** Two SELECT-only policies exist so that a caller can find a row before its Workspace is known. Each matches only the value the caller set:

| Policy | Table | Keyed on | Used for |
|---|---|---|---|
| `webhook_token_lookup` | `triggers` | `app.webhook_token` | Webhook intake by token |
| `resume_token_lookup` | `step_runs` | `app.resume_token_hash` | Wait resume by token hash |

Global tables have no RLS at all. The allowlist in `tests/tenancy/registry.py` names them: `crypto_canary` and `jobs`, the tenant root `workspaces` (its policy is on `id`), and the migration bookkeeping table. `jobs` holds no tenant rows; its `workspace_id` only names the Workspace a Job is about.

**Tests.** `tests/tenancy/test_catalog.py` reads `pg_catalog` after migrations and fails on any non-allowlisted table that lacks the column, RLS, policy or composite keys. `tests/tenancy/test_cross_tenant.py` reads every tenant table as another Workspace and expects no rows.

## 4. State machines

### 4.1 Step statuses

| Status | Meaning | Terminal |
|---|---|---|
| `pending` | Waiting for incoming Edges to settle | no |
| `queued` | Due, or waiting to be due (`available_at`) | no |
| `running` | Claimed, holding a lease | no |
| `waiting` | Suspended: a timer, a webhook, an Approval, or child Runs | no |
| `succeeded` | Completed on a port | yes |
| `failed` | Completed as a failure (handled or unhandled, see 5.3) | yes |
| `skipped` | Never ran, because its branch was not taken | yes |
| `upstream_failed` | Never ran, because an input failed unhandled | yes |
| `cancelled` | Ended by Cancellation, timeout or retention | yes |

These are exactly the values in the `step_runs_status_check` CHECK constraint (`infra/schema.py`). The spec has no `dead` or `aggregating` status, and the code has neither.

### 4.2 Step transitions

Each change is taken under the Run row lock, and completion is fenced on `lease_id` ([ADR-0002](adr/0002-step-transitions-serialize-on-run-row.md)).

| From | To | Trigger |
|---|---|---|
| `pending` | `queued` | The trigger rule, evaluated over settled Edge states, fires |
| `pending` | `skipped` / `upstream_failed` | The trigger rule decides so |
| `pending` | `cancelled` | Run ended (`runs/end.py`) |
| `queued` | `running` | Claim (section 6.1) |
| `queued` | `cancelled` | Run ended |
| `running` | `succeeded` / `failed` | Completion, fenced on `lease_id` |
| `running` | `queued` | Retry scheduled, or Deferral by an empty outbound bucket. The Attempt is not counted for a Deferral. |
| `running` | `waiting` | Suspend (Delay, Wait, Approval, or child spawn) |
| `running` | `running` | A lapsed lease: the claim re-takes the Step with a new `lease_id` |
| `running` | `cancelled` | Run ended. The `lease_id` is cleared, so a late completion is fenced out. |
| `waiting` | `queued` | Resume by webhook, Approval decision, or all child Runs finished |
| `waiting` | `running` | A due timer or timeout is claimed directly, with `resume` set |
| `waiting` | `cancelled` | Run ended |

A Step whose budget is spent when its lease lapses is completed as `failed` with `error_class=lease_expired`, so an Error edge can take it (`begin_attempt` in `engine/queue.py`).

```mermaid
stateDiagram-v2
    [*] --> queued : root Step
    [*] --> pending : has incoming Edges
    pending --> queued : trigger rule fires
    pending --> skipped
    pending --> upstream_failed
    queued --> running : claim
    running --> succeeded
    running --> failed
    running --> queued : retry or Deferral
    running --> waiting : Suspend
    waiting --> queued : resume
    waiting --> running : timer claim
    queued --> cancelled : Run ended
    running --> cancelled : Run ended
    waiting --> cancelled : Run ended
    pending --> cancelled : Run ended
    succeeded --> [*]
    failed --> [*]
    skipped --> [*]
    upstream_failed --> [*]
    cancelled --> [*]
```

The diagram omits the `running` to `running` edge for a lapsed lease. The spec says a lapsed lease goes back to `queued`. The code keeps it `running` under a new lease (section 10).

### 4.3 Run statuses

| Status | Set by |
|---|---|
| `queued` | Creation, when `max_concurrent_runs` is full and `on_limit` is `queue`. It has no Steps and no deadline. |
| `running` | Creation, or Admission. The deadline is set here: `deadline_at = admitted_at + run_timeout_s`. |
| `succeeded` | Finalize, when `pending_steps` reaches 0 and `unhandled_failures = 0` |
| `failed` | Finalize with an unhandled failure (`failure_reason = step_failed`), a timeout (`timeout`), or an output that fails (`output_failed`) |
| `cancelled` | Cancellation (`runs/end.py`). A cancelled Run never fires the error workflow. Admission skips a queued Run that another transaction has locked, such as one being cancelled, so that Run leaves the queue. |

The spec starts the deadline at creation. The code starts it at Admission, so a Run held at the cap cannot time out before it runs (ticket 27). `engine-design.md` still describes the creation-time deadline; section 10 lists the mismatch.

Run timeouts are checked by the scheduler tick, once a second. The spec says every 5 seconds.

### 4.4 Attempt outcomes and other enumerations

- `step_attempts.outcome` (CHECK): `succeeded`, `failed`, `retry_scheduled`, `lease_expired`, `suspended`, `cancelled`, `timeout`. Only the failure outcomes spend retry budget: `retry_scheduled`, `failed`, `timeout`, `lease_expired` (`engine/queue.py` `BUDGET_OUTCOMES`).
- `run_events.kind` (CHECK): `run_status`, `step_status`, `log`. A log is capped at 200 lines per Attempt and 2,048 bytes per line.
- `approvals.status` (CHECK): `pending`, `approved`, `rejected`, `timed_out`.
- `jobs.status` (CHECK): `queued`, `running`, `succeeded`, `failed`.
- `side_effects.status` (CHECK): `pending`, `done`.

## 5. Graph semantics

### 5.1 Nodes, ports and limits

| Node | Ports | Notes |
|---|---|---|
| HTTP | `main`, `error` | Fails on non-2xx by default (`fail_on_status`). An optional `rate_limit_per_min` sets a per-host bucket; without it there is no limit. Response read capped at 5 MB. Any address and port by default (section 8.5). |
| Transform | `main` | JSONata reshaping. One Attempt by default. |
| Condition | `true`, `false` | A JSONata expression picks the port. |
| Delay | `main` | Suspends for `duration_s` only. Its wake time is the only timer. |
| Wait | `main` | Suspends with a one-time resume token. The token's hash is stored, and the raw URL is sealed. An optional timeout fails the Step as `wait_timeout`. |
| Approval | `approved`, `rejected` | Suspends until an editor decides it in the UI. A timeout sets the approval `timed_out` and fails the Step as `approval_timeout`. |
| Loop | `main` | Items come from an Expression: at most 256 KB of JSON, with no item-count limit. K concurrent children, default 5, maximum 20. |
| Sub-workflow | `main` | One Child Run, with its Workflow's output as the result. |
| Email | `main` | Sends to every address in `to` (one or more, at most 100). Transport order in section 8.5. No daily limit. |
| Discord | `main` | Webhook URL is a credential. 20 per minute per Workspace. Records its post (section 5.8). |
| Slack | `main` | Webhook URL is a credential (`slack_webhook`). `blocks`, if given, must evaluate to an array. 60 per minute per Workspace. Records its post. |
| Telegram | `main` | Bot token is a credential (`telegram_bot`). 30 per minute per Workspace. Records its send. |
| AI | `main` | One Credential kind per provider (anthropic, openai, gemini, openai_compatible); the Credential's kind is the provider. 50 per minute per Credential. Records its answer. |
| Google Sheets | `main` | `append_rows` or `read_range`, with a `google_service_account` Credential. 60 per minute per Credential. An append is recorded; a read is not. |

Every Node also has an implicit `error` port (`nodes/sdk.py`, `ERROR_PORT`). An Error edge is how a failure is handled. The default retry policy is 4 attempts, a 2 s base, a 5 min cap and full jitter, computed in SQL (`engine/transitions.py`). A Node may declare up to 10 attempts. Transform, Condition, Delay, Wait, Approval, Loop and Sub-workflow default to one Attempt. For the suspending Nodes (Delay, Wait, Approval, Loop, Sub-workflow), a crash during their resumed Attempt therefore fails the Step as `lease_expired`, and an Error edge can take it.

### 5.2 Edges and trigger rules

When a Step settles, it emits one port. Each outgoing Edge then becomes a state: the Edges from the emitted port become `fired`, and the rest become `skipped`. An unhandled failure makes every outgoing Edge `upstream_failed`. For each Edge, the target's `pending_deps` is decremented and its state is stored in `edge_states`. When `pending_deps` is 0, the target's trigger rule is evaluated (`domain/trigger_rules.py`):

| Rule | Queued when | `upstream_failed` when | Otherwise |
|---|---|---|---|
| `none_failed_min_one_success` (default) | at least one `fired` and none `upstream_failed` | any `upstream_failed` | `skipped` |
| `all_success` | all `fired` | any `upstream_failed` | `skipped` |
| `all_done` | always | never | never |
| `one_success` | at least one `fired` | no `fired` and any `upstream_failed` | `skipped` |

`skipped` and `upstream_failed` spread through the same propagation. The tests cover every rule over every mix of states (`tests/domain/test_trigger_rules.py::test_every_rule_over_every_state_mix_matches_the_table`), and the merge behaviour through the engine (`tests/engine/test_edge_states.py::test_trigger_rule_decides_the_merge_for_each_input_combination`).

### 5.3 Failures: Unhandled and handled

- **Handled.** A failed Step whose Node has an Error edge emits `error` with `{error_class, message, attempt}`. The Edge fires, and the Run still succeeds (`tests/engine/test_error_edges.py::test_handled_failure_routes_the_error_and_the_run_succeeds`).
- **Unhandled.** A failed Step with no Error edge increments `runs.unhandled_failures`. Its Run finalizes as `failed` once every Step is terminal. Independent branches finish first (`test_independent_branch_finishes_and_the_run_fails_only_when_everything_is_terminal`).
- The editor's "Continue on error" only draws the Error edge. It is not an engine mode ([ADR-0003](adr/0003-trigger-rules-over-edge-states.md)).

### 5.4 Validation

A graph is checked at save, at Publish and again at Run creation. The rules are in `domain/validation.py`:

1. 1 to 100 Nodes.
2. Keys unique and matching `[a-z0-9_]{1,40}`.
3. `(type, type_version)` known, and config valid against the Node's Pydantic model.
4. Every Edge targets an existing Node through a valid port.
5. No duplicate Edges and no self-loops.
6. Acyclic.
7. Every Template parses and references only ancestors. Rule 7 is AST-based (ticket 11).
8. Every Body Workflow exists in the same Workspace, has no reference cycle, and nests at most three levels.
9. The JSON is at most 512 KB.

Errors are returned together, as `[{node_key?, edge_id?, path, code, message}]`.

### 5.5 Versions, Drafts and pinning

- A Workflow has a mutable Draft. Publish creates an immutable Version (`kind=published`) and sets it active. A Test Run snapshots the Draft into a hidden `kind=test` Version, deduplicated by content hash.
- Rollback re-points `active_version_id` at an older Version and creates no new row (ticket 55).
- Publish resolves each Body Workflow reference to that Workflow's active Version and stores the pins in `body_versions` ([ADR-0009](adr/0009-child-versions-pinned-at-publish.md)). Runs read the pins and never resolve again. A Replay therefore runs the same child code as the original.
- A Draft can be saved while invalid (ticket 43). Publish and Run creation validate it again.

### 5.6 Child Runs: Loop and Sub-workflow

- A Loop or Sub-workflow Step suspends with `spawn_children`. In the same transaction it becomes `waiting` and its Child Runs are created on the pinned Versions (`runs/children.py`). Each Child has `trigger_kind=child`, `parent_run_id`, `parent_step_id`, `item_index`, and `depth + 1`. Depth counts from the Root Run (depth 0).
- A Child's trigger payload is `{item, index, input}`. It sees nothing of its parent's Steps, and returns a value through its Workflow's output Expression.
- The Child's deadline is the earlier of its body's timeout and the parent's deadline.
- A Child Run does not take a slot of its body Workflow's concurrency cap, and it is not counted in Runs per day. Its Steps count toward Steps per day.
- A Workflow's output Expression is evaluated when its Run finalizes. If it fails, the Run is marked `failed` with `output_failed`, even though every Step succeeded.
- **Loop.** A finishing child inserts the next child, so no more than K are open. A `loop_refill` Job takes the parent Run lock and counts open children, so K is never exceeded (`tests/engine/test_loop.py::test_at_most_k_children_are_open_at_once_and_each_finished_child_starts_the_next`). `collect: true` returns the results in item order. `collect: false` returns counts. The failure policy is `continue` (default) or `fail_fast`, which cancels this Step's open children through Jobs.
- **Lineage keys.** A Child's Lineage is `uuid5(parent lineage, item_index)`, so a Replay of a Loop gives its children the same idempotency keys (`tests/engine/test_loop.py::test_a_replay_that_reruns_a_loop_gives_its_children_the_same_lineage_keys`).

### 5.7 Replay, Re-run and the error workflow

- **Replay** is a new Run on the original Version, with `replay_of_run_id` and the same `lineage_id`. Steps not downstream of the replay point are copied as the same terminal status, with their outputs, Edge states and `reused_from_step_id`. A handled failure is copied as a handled failure. The Steps downstream of the point run again, with the same idempotency keys (`test_replay_reuses_upstream_steps_and_runs_the_failed_step_again`). Replay is allowed for failed and cancelled Runs.
- **Re-run** is a fresh Run on the current active Version, with the original trigger payload and a new Lineage. It reuses nothing.
- **Error workflow.** When a Root Run finalizes as failed, its transaction creates a Run of the Workspace's error Workflow. The payload is `{run_id, workflow{id, name, version}, failure_reason, failed_steps[{key, error_class, message}], run_url}`. It never fires for a Run of the error Workflow itself, nor for a cancelled Run. If the error Workflow is disabled, archived or unpublished, a warning event is written on the failed Run (ticket 29).
- **Dead-letter queue.** A view: Unhandled failures in failed Runs that have not been replayed (`GET /dead-letter`).

### 5.8 Side effects and idempotency

Each Step has an idempotency key, `<lineage_id>:<node key>` (`engine/runtime.py`). Section 5.7 explains Lineage. Its Attempts and its Replays share the key. The HTTP Node sends it as `Idempotency-Key` unless its config sets that header itself. A provider that honours the header can drop a repeat. Among the built-in Nodes, only the Resend send relies on it (table below).

The Email, Discord, Slack, Telegram, Google Sheets and AI Nodes also write a `side_effects` record under that key. The record is `pending` before the call and `done` after it succeeds. A Step whose record is `done` returns the recorded result and makes no call, so a retry or a Replay on the same Lineage does not repeat the send. What each Node records, and the window that remains, is:

| Node | What is recorded | The window that remains |
|---|---|---|
| Email, `smtp` or the service's default transport | The send | A crash between the send and the `done` write sends again. SMTP and Brevo have no key. |
| Email, `resend` | The send. Every send carries the key as Resend's `Idempotency-Key`, which Resend keeps for 24 hours (per the sender's code comment) | Closed by the provider key, for a retry within that window |
| Discord, Slack, Telegram | The post or send | A crash between the call and the `done` write repeats it. None of the three takes a key. |
| Google Sheets (`append_rows` only) | The append | A crash between the append and the `done` write appends the row again. Sheets has no key. Reads record nothing. |
| AI | The answer, as soon as the provider returns it, whatever it says | A crash after the provider answered and before the answer is recorded asks the provider again, so it is paid for twice and may answer differently. A failure with no answer (a 429, a 5xx, a transport error) is not recorded, so the next Attempt asks again. A Replay returns the recorded answer and makes no request. |

## 6. Queue and leases

### 6.1 The claim

`step_runs` is the queue ([ADR-0001](adr/0001-postgres-is-the-queue.md)). A claim takes one Step, in a single statement (`_CLAIM_SQL` in `engine/queue.py`):

- **Oldest due first.** A `MATERIALIZED` CTE picks the earliest due Step (`ORDER BY available_at, id`, `LIMIT 1`) with `FOR UPDATE OF s SKIP LOCKED`, and the outer `UPDATE` takes it. No Workspace is involved: the queue is one table.
- **Eligible Steps.** A `queued` or `waiting` Step whose `available_at` has passed, or a `running` Step whose `lease_expires_at` has passed. A lapsed Step is recovered by the same claim.
- **No caps.** There are no slots and no per-Workspace counters. Migration `0037_remove_hosted_limits` removed fair scheduling, so a claim does not touch a Workspace row.
- **Timers.** A due `waiting` Step is claimed with `resume = {reason: timer, payload: null}`, and its executor is called again.
- **No Run lock.** The claim takes one Step row, never the Run row ([ADR-0002](adr/0002-step-transitions-serialize-on-run-row.md)). The claim and the heartbeat therefore do not wait on a completion.

Measured: the earlier claim, which sorted Workspaces, took about 1.3 ms with four busy Workspaces (section 9). The current claim has not been measured.

### 6.2 Leases and the heartbeat

- A claim sets `lease_id` (a new UUID), `claimed_by` and `lease_expires_at = app_now() + 30 s` (`LEASE_S`).
- While an executor runs, a per-Step task renews the lease every 10 s (`engine/heartbeat.py`, `HEARTBEAT_INTERVAL_S`). The renewal updates only the Step row and is fenced on `lease_id`. A renewal that touches zero rows means the lease was recovered: the executor is cancelled and its result is dropped.
- Node execution timeouts are separate. `timeout_s` (1 to 300 s, default 30) bounds the executor with `asyncio.timeout`, in real time. A timeout is retryable, and its Attempt closes as `timeout`.

### 6.3 Begin an Attempt

After the claim, and after the outbound rate-limit check, `begin_attempt` runs in a short fenced transaction (`engine/queue.py`):

1. Lock the Run row.
2. Read the Step under its `lease_id`. No row means the lease is gone, so stop.
3. Close any dangling `step_attempts` row as `lease_expired`. That row is an Attempt that began and never completed.
4. If `failed_attempts >= max_attempts`, the Step is completed as `failed` with `lease_expired`, and no executor runs.
5. Otherwise increment `attempt`, insert the `step_attempts` row, write the `running` Run event, and return. Templates were resolved before this, so the stored input is the one the executor used.

A worker that crashed before any Attempt began spends no budget, and the Step runs as its first Attempt.

### 6.4 Completion (fenced)

The completion transaction, in order (`engine/transitions.py`):

1. Lock the Run row (`SELECT ... FOR UPDATE`).
2. Update the Step with `WHERE id = :id AND lease_id = :lease_id AND status = 'running'`. Zero rows means fenced: roll back and drop the result.
3. Close the Attempt. Its outcome is `succeeded`, `failed`, `retry_scheduled`, `timeout` or `suspended`.
4. Propagate Edge states to the downstream Steps (section 5.2).
5. Decrement `pending_steps` by the number of Steps that became terminal. At 0, finalize the Run: `failed` if `unhandled_failures > 0`, else `succeeded`.
6. If any Step became `queued`, `NOTIFY step_ready`.

Each Run's transitions are serialized on its row lock. Across Runs, locks are taken child → parent only. Cancellation reaches children through Jobs, never through the parent's transaction.

Measured: the Steps behind the throughput numbers in section 9 are `test.echo` Steps, which do no I/O.

### 6.5 Retry, Deferral, Suspend and resume

- **Retry.** A retryable failure schedules `queued` with `available_at = app_now() + backoff`, where the backoff is full jitter, `random() * min(max_delay, base * 2^(n-1))`, and a `Retry-After` larger than the backoff wins. A `Retry-After` above 15 minutes fails the Step as `rate_limited_too_long`. An HTTP-date `Retry-After` is ignored, because executors have no clock.
- **Deferral.** An empty token bucket (`rate_limit_buckets`) puts the Step back to `queued` at the refill time, with `deferrals + 1`. It is not an Attempt, its outcome is not recorded, and it uses no budget. A `step_status` event with `deferred: true` is written.
- **Suspend.** An executor returns `Suspend(wake_at_s, resume_token, spawn_children, state)`. The Step goes `waiting` with `available_at` set, and its Attempt closes as `suspended`. A suspended Attempt spends no budget. A token with no timeout leaves `available_at` NULL, so only the resume wakes the Step.
- **Resume.** A webhook resume (`POST /hooks/resume/{token}`) takes the Run lock, then the Step, then queues the Step with `resume = {reason: webhook, payload: body}`. A second call gets 409 `already_resumed`, a Step that left `waiting` gets 409 `not_waiting`, and an unknown hash gets 404. The body limit is 1 MB (413).

### 6.6 Scheduling and wake-up

- **Wake-up.** Every commit that queues a Step sends `NOTIFY step_ready`. Each worker LISTENs on a dedicated connection. When idle, it sleeps until the earlier of the next known `available_at` and 5 s (`FALLBACK_POLL_S`).
- **The scheduler loop.** Every worker runs it every second (`SCHEDULER_INTERVAL_S`, ADR-0004), beside its Step loop. Each tick:
  - ends overdue Runs, one transaction per Run, locking each Run with `FOR UPDATE SKIP LOCKED` (`engine/scheduler.py`);
  - enqueues the hourly `prune` Job, with a dedupe key for the hour;
  - reports queue depth every 30 s.
- **Cron and polling** are fired from the same scheduler loop, with unique keys (`(trigger_id, fire_time)` for cron, `poll:{trigger_id}:{key_hash}` for polling) so that a second worker cannot start the same fire.
- **The cron parser** is in `domain/cron.py`: five fields, lists, ranges and steps, no names. A DST gap is skipped, and a repeated local time fires once, at fold 0.

### 6.7 Jobs

The `jobs` table holds system work that is not a Step. A Job has a status (CHECK above), a dedupe key, and a `workspace_id` that names the Workspace it is about. Workers run Steps before Jobs (`tests/engine/test_jobs.py::test_a_worker_drains_steps_before_it_claims_a_job`). There are five kinds, and a kind not listed fails its Job (`engine/worker.py`, `_JOB_HANDLERS`):

| Kind | Purpose |
|---|---|
| `cancel_run` | Ends one Child Run. Enqueued once per open child, with dedupe key `cancel_run:{child_id}`. |
| `poll_trigger` | Makes one poll request, then starts Runs for new keys. |
| `reencrypt_credentials` | Moves rows to the newest key, in batches of `prune_batch_size`. |
| `prune` | Retention: finished Runs and finished Jobs, and old poll seen keys, in batches of `prune_batch_size` (1,000 by default). |
| `loop_refill` | Starts the next Loop child, under the parent's Run lock. |

A Job handler error marks that Job `failed`, with no retry (ticket 31). A failed `loop_refill` therefore leaves its Loop waiting until the Run's deadline. Finished Jobs older than 7 days are pruned by the hourly `prune` Job, so the table does not grow without limit.

### 6.8 Shutdown

On SIGTERM, the stop flag is set at once, before uvicorn drains HTTP connections (`infra/shutdown.py`; uvicorn alone waits for open SSE streams, which can stay open for minutes). The worker claims nothing more and waits `SHUTDOWN_GRACE_S`. Steps still running at the deadline are cancelled without a write, and their leases lapse. Another worker then recovers them under the budget (`tests/faults/test_graceful_shutdown.py::test_sigterm_abandons_a_step_past_the_grace_and_another_worker_recovers_it`). The stopper's timeout must exceed the grace for the drain to complete.

### 6.9 The clock

Every time comparison in SQL uses `app_now()`, which is `clock_timestamp()` unless a connection sets `app.fake_now` (tests only). Leases, `available_at`, deadlines, backoff and cron all use it, so one clock controls them ([ADR-0008](adr/0008-database-owns-the-clock.md)). `scripts/lint_no_now.py` runs in CI and rejects `now()` and `CURRENT_TIMESTAMP`, and `tests/test_lint_no_now.py::test_source_tree_is_clean` checks the tree. The lint matches text only (section 7).

### 6.10 Lock order

- Run → Workflow → queued Run, for Admission. Admission takes queued Runs with `SKIP LOCKED`, so a Run that another transaction holds (for example, one being cancelled) is skipped. Run creation and a cap change lock only the Workflow row.
- Every Workflow row lock is `FOR NO KEY UPDATE`. That mode does not conflict with the `KEY SHARE` locks that foreign-key checks take, so inserts that reference a row never wait on an admission or a claim.
- Run → Step, for any transaction that ends Steps.
- The claim locks one Step with `SKIP LOCKED` and nothing else, so it never waits.
- Child → parent, across Runs ([ADR-0002](adr/0002-step-transitions-serialize-on-run-row.md)). A child never locks its parent through a path the parent holds.
- The heartbeat locks only its Step row.

The full list is in [docs/agents/engine-design.md](agents/engine-design.md) ("Lock order"). The deadlock that the test `test_concurrent_finalizes_of_one_workflow_admit_without_deadlock` covers came from a `FOR KEY SHARE` taken by a foreign-key check, and it was fixed by locking the Workflow row `FOR NO KEY UPDATE` everywhere (ticket 27).

### 6.11 Polling Triggers

A polling Trigger's config has a `source`: `http` (the default, and what a stored config without `source` means) or `imap` (`triggers/poll.py`). Each poll runs as a `poll_trigger` Job (`engine/poll_trigger.py`), and the source is read outside any transaction.

- **HTTP source.** It makes a request, takes the items with a JSONata Expression, and gives each item a dedupe key (a string or a number). Its Credential can be `bearer`, `header`, `basic`, `query` or `google_service_account`.
- **IMAP source.** It reads one mailbox (default `INBOX`) with a search (`ALL`, `UNSEEN`, `FROM <address>` or `SUBJECT <text>`). Its items are messages, and each key is `<UIDVALIDITY>:<UID>`. The poll lists the newest 50 matching UIDs, then fetches the ones not yet seen with `BODY.PEEK[]`, so reading never sets `\Seen`. The Credential is an `imap` one.
- **Seen keys.** `poll_seen_keys` holds a hash of each key seen. A new key's Run is created in the same transaction as its seen row, and a refused Run rolls both back, so a later poll picks the key up. At most 50 Runs start per poll.
- **State.** `triggers.poll_state` holds the IMAP source's last UIDVALIDITY. `triggers.baseline_done` records that the first poll ran.
- **Baseline and re-baseline.** A poll on a Trigger with no Baseline yet records every key it sees and starts no Runs. So does a poll whose UIDVALIDITY differs from the stored one, which means the server renumbered the mailbox. A re-baseline does not bump `poll_generation`.
- **Failures.** A read that fails (an HTTP error status, a refused address, an IMAP login or mailbox error) is a failed poll, and the Job still completes. After 10 consecutive failed polls the Trigger is disabled.

## 7. Guarantees and where they stop

Each row gives the guarantee, the mechanism, the gap that remains, and the test that proves the mechanism. Test paths are relative to the repository root. Each test named here exists; `grep` confirms it.

| Guarantee | Mechanism | Gap | Test |
|---|---|---|---|
| A Step commits exactly once when its worker dies at any failpoint | Completion fenced on `lease_id` under the Run lock; lease recovery in `begin_attempt` | Execution is at-least-once: an executor killed after an external call and before commit runs again. Its idempotency key is the same, but only the provider can honour it. | `tests/faults/test_crash_recovery.py::test_a_worker_killed_at_a_failpoint_leaves_each_step_committed_exactly_once` |
| A late completion from a lapsed lease changes nothing | Zero-row fenced `UPDATE` on `lease_id` | The fenced Attempt's log lines can still be written (ticket 14) | `tests/engine/test_leases.py::test_a_completion_from_a_lapsed_lease_is_fenced_out` |
| A lapsed lease is recovered under the retry budget and fails when the budget is spent | Claim takes lapsed `running` Steps; `begin_attempt` closes the dangling Attempt | A crashed Attempt's external side effect may happen twice (see the first row) | `tests/engine/test_leases.py::test_a_lapsed_lease_with_no_attempts_left_fails_the_step_and_the_late_result_is_dropped`; `tests/faults/test_crash_recovery.py::test_a_recovered_step_reruns_under_the_retry_budget_and_fails_when_it_is_spent` |
| A slow executor keeps its lease | Heartbeat every 10 s, on the Step row only | A renewal and a completion of the same Step can queue for one short `UPDATE` | `tests/engine/test_leases.py::test_a_heartbeat_renews_the_lease_so_a_slow_executor_is_not_recovered` |
| Every Step is terminal and every Run finalizes exactly once | `pending_steps` counter taken to 0 under the Run lock; Edge-state propagation | The property test runs 25 derandomized examples, each with an oracle written in the test. It has not been mutation-tested (ticket 22). | `tests/engine/test_graph_invariants.py::test_random_graphs_hold_the_engine_invariants`; `tests/engine/test_edge_states.py::test_merge_after_twenty_parallel_branches_runs_exactly_once_under_concurrent_drains` |
| A merge runs once when four workers race on its branches | Run lock serializes completions; one `pending_deps` decrement per Edge | The test uses 25 Runs per batch, not the spec's 200 (ticket 24) | `tests/faults/test_concurrency.py::test_four_workers_enqueue_the_merge_exactly_once_per_run` |
| Trigger rules decide merges, and skips do not spread through a merge | Edge states; the rule is a pure function over them (ADR-0003) | None known. The default rule lets a merge run after one branch fired, by design. | `tests/domain/test_trigger_rules.py::test_every_rule_over_every_state_mix_matches_the_table`; `tests/engine/test_edge_states.py::test_trigger_rule_decides_the_merge_for_each_input_combination` |
| Retries back off, and the error class decides whether a failure is retried | Full-jitter backoff in SQL; `domain/retries.py` classification | A read timeout on a POST is retried, so the request can be sent twice if the provider ignores `Idempotency-Key`. `Retry-After` as an HTTP-date is ignored (ticket 23). | `tests/engine/test_retries.py::test_the_backoff_doubles_up_to_the_node_max_delay`; `tests/engine/test_retries.py::test_by_default_a_step_makes_four_attempts_and_then_fails_the_run`; `tests/nodes/test_http_classification.py::test_retry_after_over_fifteen_minutes_fails_as_rate_limited_too_long` |
| A failure fails the Run only if no Error edge handles it | Unhandled-failure count on the Run; Error port in propagation | None known | `tests/engine/test_error_edges.py::test_handled_failure_routes_the_error_and_the_run_succeeds`; `tests/engine/test_error_edges.py::test_unhandled_failure_without_an_error_edge_fails_the_run` |
| A Deferral is not an Attempt and uses no budget | Deferral writes `queued` with `deferrals + 1` and no `step_attempts` row | Poll requests skip the outbound buckets (ticket 54) | `tests/engine/test_rate_limits.py::test_deferrals_do_not_spend_the_retry_budget` |
| Two claims never take the same Step | `FOR UPDATE ... SKIP LOCKED` in the claim | None known | `tests/engine/test_tracer_bullet.py::test_two_concurrent_drains_run_each_step_once_and_finalize_once` |
| Admission never exceeds `max_concurrent_runs` | Admission under the Workflow lock | The finalize-versus-create race has no deterministic test (ticket 30) | `tests/engine/test_admission.py::test_concurrent_starts_cannot_both_take_the_last_slot` |
| A Run ends at its deadline, once, even with two scheduler loops | `FOR UPDATE SKIP LOCKED` per Run; deadline set at Admission | The deadline starts at Admission, not creation (ticket 27). Ends happen within one tick (about 1 s). | `tests/engine/test_run_timeouts.py::test_an_overdue_run_fails_with_timeout_and_its_steps_are_cancelled`; `tests/engine/test_run_timeouts.py::test_two_concurrent_scheduler_loops_end_each_overdue_run_exactly_once` |
| Cancellation stops a Run at once, and a late completion changes nothing | `end_run` under the Run lock; `lease_id` cleared; late completion fenced | A side effect already in flight may still happen. An Approval stays `pending` after its Run is cancelled (ticket 50), though the pending list hides it. The root span is not emitted (ticket 56). | `tests/engine/test_cancellation.py::test_cancelling_a_running_run_ends_it_and_its_steps_at_once`; `tests/engine/test_cancellation.py::test_a_late_completion_after_cancel_changes_nothing` |
| Cancelling a parent ends its Child Runs and grandchildren | `cancel_run` Jobs, one per open child, under each child's own lock | Fan-out is asynchronous: a child runs until its Job does. A child that cannot be locked is still ended by its Job. | `tests/engine/test_cascading_cancel.py::test_cancelling_a_parent_enqueues_a_cancel_job_and_drains_to_its_child_and_grandchild`; `tests/faults/test_cancel_cascade_concurrency.py::test_cancels_racing_child_completions_never_deadlock_and_write_each_step_once` |
| A Replay reuses upstream outputs and keeps the Lineage's idempotency keys | Copied Steps with `reused_from_step_id`; keys from `lineage_id` | Replaying a handled failure, and replaying after a cancel, are untested (ticket 28) | `tests/engine/test_replay_rerun.py::test_replay_reuses_upstream_steps_and_runs_the_failed_step_again`; `tests/engine/test_replay_rerun.py::test_the_idempotency_key_is_the_same_across_attempts` |
| A duplicate webhook delivery is accepted once, and a changed body with the same key is refused | Unique `(workflow_id, idempotency_key)`; body hash compared | Keys live as long as the Run, and only for the Workflow they arrived on | `tests/triggers/test_webhook.py::test_idempotency_key_with_a_different_body_is_409`; `tests/triggers/test_webhook_hmac.py::test_a_refused_delivery_does_not_record_its_idempotency_key` |
| A cron fire creates one Run | `(trigger_id, fire_time)` unique key, inserted with the `next_fire_at` advance | A fire refused by the concurrency cap is logged and skipped, and that path has no integration test (ticket 36) | `tests/triggers/test_cron_triggers.py::test_two_concurrent_ticks_create_exactly_one_run`; `tests/triggers/test_cron_triggers.py::test_dst_end_to_end_skips_the_gap_and_fires_once_on_the_next_day` |
| A polled item starts one Run | Seen-key insert with `ON CONFLICT DO NOTHING RETURNING`, in the Run's transaction | At most 50 Runs per poll; the rest wait for the next poll (by design). Poll requests skip the outbound buckets (ticket 54). | `tests/triggers/test_polling_triggers.py::test_a_new_item_starts_exactly_one_run_keyed_by_its_dedupe_key`; `tests/triggers/test_polling_triggers.py::test_the_baseline_poll_records_existing_items_and_starts_no_runs` |
| An email, Discord, Slack, Telegram or Google Sheets append Step is not re-sent on Replay, and an AI Step returns its recorded answer | `side_effects` row written before the call and marked `done` after; a done row returns the recorded result (section 5.8) | A crash between the call and the update can repeat it. Only the Resend send closes this, with its key. An AI call made after a crash past the provider's answer, and before the answer is recorded, is asked again. | `tests/nodes/test_email.py::test_a_replay_from_the_email_step_reuses_the_recorded_send`; `tests/nodes/test_discord.py::test_a_replay_from_the_discord_step_reuses_the_recorded_post`; `tests/nodes/test_slack.py::test_a_replay_from_the_slack_step_reuses_the_recorded_post`; `tests/nodes/test_telegram.py::test_a_replay_from_the_telegram_step_reuses_the_recorded_send`; `tests/nodes/test_google_sheets.py::test_a_replay_from_the_append_reuses_the_recorded_append`; `tests/nodes/test_ai.py::test_a_replay_returns_the_recorded_answer_and_asks_the_provider_nothing` |
| A Workspace cannot read or write another Workspace's rows | RLS `tenant_isolation`, forced; composite foreign keys; the `aw_api` role | The engine's `aw_engine` role bypasses RLS, so its isolation is the code and its tests (ADR-0005). Global tables have no RLS. | `tests/tenancy/test_cross_tenant.py::test_workspace_a_rows_are_invisible_to_workspace_b`; `tests/tenancy/test_cross_tenant.py::test_missing_tenant_setting_reads_nothing`; `tests/tenancy/test_catalog.py::test_every_non_allowlisted_table_is_a_complete_tenant_table` |
| A pre-tenant lookup finds only the row whose key the caller set | SELECT-only policies keyed on `app.*` settings | None known | `tests/tenancy/test_resume_lookup.py::test_the_lookup_policy_finds_a_wait_in_another_workspace_only_by_its_hash` |
| A credential's ciphertext is bound to its Workspace and row | AES-256-GCM, fresh 96-bit nonce, AAD `workspace_id \|\| credential_id` | A rotation needs an operator to run the job and check it (section 8.3) | `tests/infra/test_crypto.py::test_wrong_workspace_in_the_aad_fails`; `tests/infra/test_crypto.py::test_the_first_key_encrypts_and_older_keys_still_decrypt`; `tests/engine/test_key_rotation.py::test_the_job_moves_every_credential_and_the_canary_to_the_current_key` |
| A secret does not appear in API responses, audit rows or logs | Per-Step redactor for raw, base64 and URL-encoded forms; write-only credential API | A secret written as a bare JSON number is not scrubbed. A secret in a trigger payload is unknown to the redactor until a credential fetch registers it. Values under four characters are not registered (ticket 32). | `tests/engine/test_redaction.py::test_every_raw_and_encoded_form_is_replaced`; `tests/test_credentials.py::test_no_response_or_audit_row_or_stored_column_holds_the_secret`; `tests/nodes/test_http_credentials.py::test_a_response_carrying_the_secret_in_other_encodings_is_scrubbed` |
| With `HTTP_STRICT_NETWORK=true`, outbound HTTP cannot reach a blocked address, including through a redirect | The guard resolves DNS itself, checks every address, and connects to the checked IP with the original Host and SNI. Redirects are followed by hand and each is re-checked. | By default the guard is permissive (ADR-0010). HTTPS end to end is not tested, since there is no TLS fixture. The IPv4-translated, 6to4 and Teredo forms are not covered (ticket 16). | `tests/infra/test_ssrf.py::test_blocked_ranges`; `tests/nodes/test_http_network_policy.py::test_with_the_strict_setting_a_private_address_on_a_standard_port_is_refused`; `tests/nodes/test_http.py::test_a_redirect_to_the_metadata_address_is_blocked_before_connecting`; `tests/nodes/test_http.py::test_six_redirects_fail_with_too_many_redirects` |
| A signed webhook is accepted only if its signature matches, and the signature is checked before the body is parsed | Constant-time `compare_digest`; checked before intake (`triggers/signature.py`) | Generic signing with a timestamp header does not enforce freshness (ticket 35). Webhook tokens are stored in plaintext (ticket 34). | `tests/triggers/test_webhook_hmac.py::test_the_signature_is_checked_before_the_body_is_parsed`; `tests/triggers/test_webhook_hmac.py::test_stripe_style_signature_with_a_stale_timestamp_is_refused` |
| Old data is deleted | Hourly `prune` Job, in batches of `prune_batch_size`; finished root Runs older than `RETENTION_DAYS` (30 by default) | Deletion is the only recovery. There are no backups, and no partitioning. | `tests/engine/test_retention.py::test_prune_deletes_finished_root_runs_older_than_thirty_days_by_default`; `tests/engine/test_retention.py::test_retention_follows_the_setting` |
| Every change to a Workspace's settings or credentials is in the audit log | Audit row in the same transaction as the change | The audit row is written even if the request later fails (it is rolled back with the change, as tested) | `tests/test_audit.py::test_settings_change_is_audited_with_flat_field_names`; `tests/test_audit.py::test_name_too_long_is_rejected_and_audit_entry_rolls_back` |
| A worker that receives SIGTERM claims nothing more and recovers its Steps through their leases | `stop` flag set first; `SHUTDOWN_GRACE_S`; leases lapse | Steps still running at the deadline are re-run, so their side effects may repeat. The host's kill timeout must be longer than the grace. | `tests/engine/test_graceful_shutdown.py::test_after_stop_no_new_step_is_claimed_even_when_some_are_queued`; `tests/faults/test_graceful_shutdown.py::test_sigterm_abandons_a_step_past_the_grace_and_another_worker_recovers_it` |
| A durable wait survives the worker that started it | Suspended state in the database; any worker resumes a due Step | The resume token is one-time, and a Wait without a timeout never times out | `tests/faults/test_suspend_across_restarts.py::test_a_delay_suspended_by_a_worker_that_exited_is_resumed_by_another`; `tests/triggers/test_wait_resume.py::test_a_second_resume_returns_409` |
| A Loop never runs more than K children, and its items are bounded | Refill under the parent's Run lock; items capped at 256 KB of JSON | Items larger than the cap are refused, not paged (out of scope). A failed `loop_refill` Job is not retried, so its Loop waits until the Run's deadline. No test covers that consequence. | `tests/engine/test_loop.py::test_at_most_k_children_are_open_at_once_and_each_finished_child_starts_the_next`; `tests/engine/test_loop.py::test_items_over_256_kib_of_compact_json_fail_the_step`; `tests/engine/test_loop.py::test_more_than_one_hundred_items_are_allowed` |
| A Sub-workflow is pinned to the version it was published with | Pins in `body_versions` (ADR-0009) | A new Body version applies only when the parent is published again. The editor shows a banner (ticket 55). | `tests/engine/test_subworkflow.py::test_a_published_parent_keeps_the_body_version_it_pinned` |
| JSONata evaluation is bounded, and it agrees with the JS library on the shared corpus | Guardrails: stack 200, sequence 10,000, 200 ms timeout, RE2; one `Expressions` interface (ADR-0007) | Nine known divergences, pinned on each side in `tests/corpus/known_divergences.json`. The Python engine is authoritative, so an editor preview can differ from a Run in those cases. | `tests/infra/test_expressions.py::test_endless_loop_times_out_within_a_second`; `tests/infra/test_expression_corpus.py::test_corpus_case` |
| Metrics carry no Workspace or Workflow label | Label set in `infra/metrics.py` | The `now()` lint matches text only, so another spelling of the clock is not caught | `tests/engine/test_observability.py::test_metrics_count_a_run_and_carry_only_the_allowed_labels`; `tests/test_lint_no_now.py::test_source_tree_is_clean` |
| A Run's trace has one root and one span per Attempt | Trace id is the Run id; root span id derived from it (`infra/tracing.py`) | A timed-out or cancelled Run has no root span (ticket 56). A child Run starts its own trace rather than joining its parent's. An Attempt whose worker crashed is exported only when its lease lapses. | `tests/engine/test_tracing.py::test_three_step_run_is_one_trace_parented_to_the_derived_root`; `tests/engine/test_tracing.py::test_an_attempt_whose_lease_lapsed_is_exported_as_a_lease_expired_span` |
| A reconnecting client resumes its stream without a gap | Event ids are `run_events.seq`, bumped under the Run lock, so resume is in commit order | Nothing caps the streams per process, and each one holds a connection (section 11). | `tests/api/test_sse.py::test_reconnect_resumes_after_last_event_id`; `tests/api/test_sse.py::test_a_stream_stays_open_past_the_old_time_limit` |
| A Run's output is set only when its output Expression succeeds | The output Expression is evaluated at finalize, and a failure fails the Run as `output_failed` | A Run whose Steps all succeeded still ends `failed` when its output Expression fails | `tests/engine/test_subworkflow.py::test_an_output_expression_that_fails_to_evaluate_fails_the_run` |
| A suspending Node's resumed Attempt is retried only within its budget | Only failure Attempts count against the budget. A lapsed resumed Attempt is a `lease_expired` Attempt. | Delay, Wait, Approval, Loop and Sub-workflow default to one Attempt, so a crash during their resumed Attempt fails the Step as `lease_expired` (an Error edge can take it) | `tests/engine/test_suspend.py::test_a_resumed_attempt_that_lapses_counts_against_the_budget` |
| Run history is append-only | Trigger on `run_events` (`0012_run_events.py`) | None known | `tests/engine/test_run_events.py::test_run_events_are_append_only` |

## 8. Tenancy and security

The app has no accounts and one local owner ([ADR-0012](adr/0012-no-accounts-single-local-owner.md)). What protects it is where it listens, the Host and CSRF checks in 8.2, and the credential and outbound rules below.

### 8.1 Isolation

Section 3.2 covers RLS, the roles and the pre-tenant lookups. Three points matter for the claim of isolation:

- Tenant isolation through RLS covers the request path (`aw_api`). The scheduling core (`aw_engine`) bypasses RLS, so isolation there is the code's scoping (every query names a Workspace or a Run) and its tests. ADR-0005 says so.
- Composite foreign keys mean a row in one Workspace cannot reference a row in another, even though RLS does not stop a reference.
- The catalog test and the cross-tenant test (section 3.2) run on every CI build.

### 8.2 No accounts, Host allowlist and CSRF

- **One owner.** Every request resolves to the fixed local owner in the one Workspace, created at the first start (`api/context.py`). Sign-up, login, sessions, password reset, API keys and roles are removed, and migration `0036_local_mode` drops their tables ([ADR-0012](adr/0012-no-accounts-single-local-owner.md)). Audit rows and Approval decisions record `local` as the actor.
- **Host allowlist.** `/api` and the SPA answer only to `localhost`, `127.0.0.1`, `[::1]` and the names in `AW_ALLOWED_HOSTS`. Any other Host gets 403 `host_not_allowed`, which stops DNS rebinding (`api/host_guard.py`). `/hooks/` is exempt: webhooks and Wait resume URLs are called from other machines and carry their own token.
- **CSRF.** Every mutating `/api/` request needs a non-empty `X-Requested-With` header (`api/csrf.py`). That header forces a CORS preflight, and the API sends no CORS headers, so a page on another site cannot write.
- **Port.** Compose publishes the port on `127.0.0.1` only. The image does not trust `X-Forwarded-For`.

### 8.3 Credentials, keyring and rotation

- **Encryption.** AES-256-GCM with a fresh 96-bit nonce for each write. The AAD is `workspace_id || credential_id` (`infra/crypto.py`), so a ciphertext moved to another row or Workspace fails to decrypt.
- **Keyring.** `SECRET_KEYS` is `vN:<base64 32 bytes>,...`. The first entry encrypts, and every entry decrypts. There is no default: an unset value stops the process. A canary row is decrypted at startup, and the process refuses to serve if it cannot be read.
- **Rotation.** Prepend a key. The `reencrypt_credentials` Job moves rows to it in batches. `ops/key_status.py` prints the rows per key version, and an old key is removed only after it reports zero rows on that key. A process that still runs the old keyring while another runs the new one can write an old-key row after the Job has finished. The Job is not re-armed for the same version, so the status check is the safeguard (ticket 33, [docs/local.md](local.md)).
- **Binding.** A credential is referenced only through a typed field (`x-aw-widget: credential_field`). A Template cannot reach it (`tests/nodes/test_http_credentials.py::test_a_template_cannot_reach_a_credential`). A secret of the wrong kind is refused before any request (for example, a Discord credential used by HTTP). The API returns metadata only, and never the secret.
- **Engine reads.** Executors that need a credential read it through the `aw_api` path, with the Step's Workspace set (ADR-0005).
- **Kinds.** A kind fixes the shape of its secret, which is checked when the Credential is saved (`domain/credentials.py`, `CREDENTIAL_KINDS`). Each kind is used by these Nodes or Triggers:

  | Kind | Secret | Used by |
  |---|---|---|
  | `bearer`, `header`, `basic`, `query` | a token; a header name and value; a username and password; a parameter and value | HTTP Node; HTTP polling source |
  | `google_service_account` | `key_json` (the key file) and `scopes` | Google Sheets Node; HTTP Node; HTTP polling source |
  | `discord_webhook`, `slack_webhook` | `url` | Discord Node; Slack Node |
  | `telegram_bot` | `token`, in the form `<digits>:<characters>` | Telegram Node |
  | `smtp` | host, port, username, password, security | Email Node |
  | `resend` | `api_key` and `from`, one bare address | Email Node |
  | `imap` | host, port, username, password, security (default `ssl`) | IMAP polling source |
  | `anthropic`, `openai`, `gemini` | `api_key` | AI Node |
  | `openai_compatible` | `base_url` and an optional `api_key` | AI Node |

- **Display value.** `credentials.display_value` is the one non-secret detail the Credentials list shows (`display_value()` in `domain/credentials.py`). It is stored in plaintext, so it is never a value from `secret_values`: tokens, keys and webhook URLs have none. Credentials saved before migration `0044` have no value until their secret is replaced. There is no backfill, because the migration has no keyring.
- **Google access tokens.** A `google_service_account` Credential gives a bearer token through `CredentialsPort.access_token` (`engine/credentials.py`). The engine signs a JWT assertion with the key (RS256, `domain/google_jwt.py`) and trades it at the key's `token_uri` for an access token, with the jwt-bearer grant. Tokens are cached per process, not stored, and each entry is refreshed five minutes before Google says it expires. The cache is keyed by the Credential's `updated_at`, so an edit forces a new exchange. Each use registers the token with the Attempt's redactor.

### 8.4 Redaction

A per-Step redactor registers each secret that the Step resolves, in its raw, base64 and URL-encoded forms, and replaces those in logs, error messages, stored input and output. A value under four characters is not registered, since it cannot be found reliably. The longest matching form wins (`engine/redaction.py`). Executor exceptions are logged as their type and a scrubbed message, without a traceback.

### 8.5 Outbound protection

- **SSRF guard.** Two policies (`infra/http.py`). The default is permissive, as for a local install: localhost, private addresses and any port are allowed, so a Workflow can call the user's own services. `HTTP_STRICT_NETWORK=true` selects the strict policy: only `http` and `https`, on ports 80 and 443, and no blocked address range. Under either policy the guard resolves the name itself, rejects the name if any answer fails the policy, and connects to the checked address with the original Host and SNI. So the address it checked is the one it uses, and there is no rebinding window between check and connect. The strict policy's blocked ranges are listed in the spec; `tests/infra/test_ssrf.py::test_blocked_ranges` covers them, and IPv4-mapped IPv6 addresses are unwrapped and checked. Redirects are followed by hand, at most five, and each is checked again. The IMAP polling source and the `smtp` Credential sends use the same `vet_host` check (`infra/http.py`). The connection goes to the checked address, and TLS is verified against the host name the Credential gives (`_PinnedSMTP` in `infra/email.py`; `infra/imap.py`). Those protocols use other ports, so the strict policy's 80/443 rule is not applied to them. The HTTP client has no cookie jar, so one Workspace's cookies cannot reach another (`tests/nodes/test_http.py::test_one_workers_cookies_are_never_sent_to_another_request`).
- **Policy.** `HTTP_STRICT_NETWORK` (default `false`) selects the policy for HTTP Nodes, polling Triggers (both sources) and `smtp` Credential sends. The service's own `SMTP_*` settings are not checked. Only test fixtures inject an exact allowlist (`tests/infra/test_ssrf_policy_only_in_tests.py`).
- **Email.** The Email node tries, in order: a Credential chosen on the Node (`smtp` or `resend`), Brevo's HTTPS API when `BREVO_API_KEY` is set, the fallback `SMTP_HOST` (compose sets it to the local mail catcher), and the log. Any recipient is allowed, up to 100 in `to`. There is no daily limit. Its output's `delivery` names the transport that was used (`smtp`, `resend`, `brevo` or `logged`; see [docs/local.md](local.md)).
- **Webhook intake.** There is no rate limit on intake. Payloads are at most 1 MB. HMAC supports `generic`, `stripe` and `slack` schemes, with `sha256` or `sha1`, hex or base64, and an optional timestamp with a ±5 minute tolerance.

### 8.6 Rate limits

There are no quotas: no daily Run or Step limits, and no limits on Workflows per Workspace, Nodes per Workflow, emails or webhook deliveries. Outbound limits remain for five integration Nodes and for HTTP. Each is a token bucket, and an empty bucket defers the Step (section 6.5) without spending a retry. The bucket key decides the scope: a Workspace, or a Credential.

| Limit | Default | Where it is enforced |
|---|---|---|
| Slack posts | 60 per minute per Workspace, one bucket for every Slack webhook | Constant in the Slack node, not a setting |
| Telegram messages | 30 per minute per Workspace | Constant in the Telegram node |
| Discord posts | 20 per minute per Workspace | Constant in the Discord node, not a setting |
| AI requests | 50 per minute per Credential | AI node |
| Google Sheets calls | 60 per minute per Credential, reads and appends | Google Sheets node |
| HTTP requests | Off. With `rate_limit_per_min` set on the node, that many per minute per host | HTTP node |

Email, Resend and the polling Triggers have no bucket. Poll requests skip the outbound buckets (section 7).

The size and shape limits that remain are not quotas:

| Limit | Value |
|---|---|
| Nodes per graph | 1 to 100 (`domain/validation.py`) |
| Graph JSON | 512 KB |
| Loop items | 256 KB of JSON |
| Email recipients | at most 100 in `to` |
| Webhook body | 1 MB |
| Step output | 256 KB (section 1) |
| Run timeout (`run_timeout_s`) | 7 days maximum, a database CHECK |

Cron has no minimum interval. A polling Trigger's interval has a floor of 1 s.

### 8.7 Running context

The project runs locally only ([ADR-0010](adr/0010-local-only-no-deployment.md)): `docker compose up` starts Postgres and the app on one machine. There is no production configuration, so the limits above are the only limits. There are no backups: `docker compose down -v` resets the database. ADR-0010's table says what changed from the hosted plan.

## 9. Measured limits

Planned values come from the spec. Measured values are recorded from local runs of the app. The memory rows are historical: the memory budget and the RSS watchdog were removed later (ADR-0010), so there is no memory limit now.

| Metric | Planned | Measured |
|---|---|---|
| App idle RSS (`AW_ROLE=all`, no traffic) | Whole app within about 500 MB (spec, user story 101). The watchdog (`RSS_WARN_MB`, which warned above 250 MB) has been removed. | Idle: 86.5 MB (Linux, Python 3.12, uvicorn, one process, Postgres 17 container with the compose flags). |
| App loaded RSS (under light load) | Same as above. | After 3,000 `GET /api/v1/health` requests at concurrency 20: 86.6 MB. This is the health endpoint only, not a workflow load. |
| Postgres memory | No figure in the spec. It shared the roughly 500 MB budget with the app. The earlier compose settings were `max_connections=20`, `shared_buffers=64MB`, `work_mem=2MB`; compose now uses Postgres defaults. | Container memory (`docker stats`, Postgres 17 with the earlier compose flags): 27.7 MiB idle, 36.4 MiB after the same load as above. |

Notes on the measurements:

- The numbers come from a developer machine. They show the trend only.
- App RSS is the process `VmRSS` from `/proc/self/status`. Postgres figures are container memory from `docker stats`, which includes more than the Postgres process.
- How to measure is in [docs/local.md](local.md), "Measuring memory".

### Queue and intake measurements (ticket 57)

Load tests in `tests/load/`, run with `make load` (`uv run pytest -m load tests/load -s -q`, about 3 minutes). They are deselected by default, so `uv run pytest` and CI do not run them. They use the real clock and the shape the app runs in: worker processes running `Worker.run_forever` (`tests/load/worker_entry.py`), each with its own pool and 4 Steps in flight. Run on 2026-12-06, before fair scheduling and the per-Trigger webhook bucket were removed. The throughput rows have two runs each (first and second values). The claim and webhook rows are one run each.

Machine: a sandboxed Linux container, 4 CPUs (`nproc`), 16 GB RAM. Python 3.12.13 (the project venv). Postgres 17 in a testcontainer with the default container flags. Load is generated by the test process on the same host.

| Measurement | Setup | Measured (run 1 / run 2) |
|---|---|---|
| Queue throughput, 1 worker | 500 Runs of a 3-Step chain (1500 Steps), 4 Workspaces | 63.3 / 77.1 Steps/s (21.1 / 25.7 Runs/s), first claim to last finish 23.7 / 19.5 s |
| Queue throughput, 2 workers | same | 133.1 / 131.6 Steps/s (11.3 / 11.4 s) |
| Queue throughput, 4 workers | same | 128.2 / 116.0 Steps/s (11.7 / 12.9 s) |
| Queue throughput, 4 workers, 200 idle Workspaces | same, plus 200 Workspaces with no work | 86.6 / 112.4 Steps/s (17.3 / 13.3 s) |
| Claim alone, 4 busy Workspaces (the earlier fair claim) | 200 claims, each rolled back, 1 process | p50 1.34 ms, p95 1.94 ms, mean 1.47 ms (one run) |
| Claim alone, plus 200 idle Workspaces (the earlier fair claim) | same | p50 1.68 ms, p95 2.29 ms, mean 1.82 ms (one run) |
| Webhook intake, one Trigger (the per-Trigger bucket, since removed) | 1000 POSTs, distinct keys, 32 clients, in process | 65 accepted (202), 935 refused (429). Accepted 11.3/s over 5.7 s. 202 p50 552 ms, p95 678 ms. 429 p50 156 ms, p95 257 ms |
| Webhook intake, 100 Triggers | 1000 POSTs (10 per Trigger), 32 clients | 1000 accepted, 81.7/s over 12.2 s. 202 p50 392 ms, p95 524 ms. Every accepted POST made one Run. 200 identical retries answered 200 with the same Run. 20 retries with another body answered 409. No Run added |

Notes on the measurements:

- Queue lag is `started_at - available_at` per Step, the first Attempt's start. The first Attempt begins right after the claim, so the figure is the claim lag plus a few milliseconds of worker work before execution.
- The Steps are `test.echo`, which does no I/O. Real Nodes (HTTP, email, Discord) are slower per Step.
- **These runs had a cap of three running Steps per Workspace** (fair scheduling, removed by `0037`). The flood drained 1000 Steps in about 17 s, about 60 Steps a second. Since the cap is gone, these rows do not describe one Workspace on its own.
- **The single-Trigger row measured the per-Trigger bucket** (a burst of 60, then one delivery a second), which has been removed. The 100-Trigger row measures the intake path.
- Webhook latency is queueing. By Little's law, 32 clients at 82 accepted deliveries a second give about 0.39 s per request, which matches the 392 ms p50. The API pool had 5 connections in these runs, so the queue sat in the pool. It now has 10, with 10 overflow.
- Worker scaling flattens at 2 workers. Each worker process used a full CPU, and the 4 CPUs are shared with the test process and Postgres. The 4-worker rows are therefore CPU-bound on this machine, not a measure of the engine on four machines.
- Run-to-run variation is about 20 % on throughput (1 worker: 63 and 77 Steps/s). Read the rows as ranges.
- **The fair claim sorted Workspaces on every call.** That sort, and the Workspace counters, were removed by migration `0037`. The claim rows above are historical. The current claim is a single oldest-due query, and it has not been measured.
- These numbers describe this container and nothing else.

## 10. Trade-offs, linking the ADRs

Each ADR is a file in [docs/adr/](adr/). The trade-off is the one the ADR accepts.

| ADR | Decision | Trade-off accepted |
|---|---|---|
| [0001](adr/0001-postgres-is-the-queue.md) | Postgres is the queue (`step_runs`, `SKIP LOCKED`), with no broker. | A lower throughput ceiling than a dedicated broker. Measured in section 9. Timed wake-ups and lease recovery come from the same claim query. |
| [0002](adr/0002-step-transitions-serialize-on-run-row.md) | Step transitions lock the Run row; locks go child → parent; completion is fenced on `lease_id` | Completions within one Run are serialized. Claims are not, so throughput is kept. |
| [0003](adr/0003-trigger-rules-over-edge-states.md) | Trigger rules over Edge states; the default is `none_failed_min_one_success` | Users must learn that failure is routed through Error edges, not propagated. |
| [0004](adr/0004-no-scheduler-singleton.md) | Every worker runs the scheduler loop; no advisory-lock singleton | Concurrent loops need unique keys and `SKIP LOCKED`, and each worker runs the tick. Advisory locks would add nothing (ADR-0010). |
| [0005](adr/0005-rls-two-roles.md) | RLS enforced for `aw_api`; `aw_engine` bypasses it; composite tenant foreign keys | The engine's tenant safety is its code and tests, not the database. |
| [0006](adr/0006-spa-served-same-origin.md) | FastAPI serves the SPA on the API's origin, so there is one image and no CORS | No separate frontend host or CDN. A custom domain would need a proxy in front, not a split. |
| [0007](adr/0007-jsonata-expressions.md) | JSONata for Templates, Conditions and Transform | Single-maintainer Python port, nine divergences pinned in the corpus, and the Python engine is authoritative. |
| [0008](adr/0008-database-owns-the-clock.md) | All time comparisons use `app_now()` | A lint that matches only the text `now()` and `CURRENT_TIMESTAMP`. |
| [0009](adr/0009-child-versions-pinned-at-publish.md) | Body Workflow versions pinned at publish | A new body version applies only when the parent is published again. The editor shows a banner. |
| [0010](adr/0010-local-only-no-deployment.md) | Runs locally only; no deployment; no backups. The hosted-plan limits were removed, and the ADR's table lists each one | No backups, and no protection beyond the listening address and the browser checks ([ADR-0012](adr/0012-no-accounts-single-local-owner.md)). |
| [0011](adr/0011-tailwind-radix-lucide-frontend.md) | The frontend uses Tailwind, Radix primitives (shadcn style) and Lucide icons | A larger dependency set and a build with tooling. Components are copied into `src/components/ui/`, so they can be changed. |
| [0012](adr/0012-no-accounts-single-local-owner.md) | No accounts: one fixed local owner in one hidden Workspace. Workspaces, RLS and the two roles are kept | With no login, the app is protected only by where it listens and by the browser checks (section 8.2). |
| [0013](adr/0013-trigger-cards-are-not-nodes.md) | Triggers are drawn as cards on the canvas but are not Nodes | The dashed link is drawn, not stored, so it cannot be edited. |
| [0014](adr/0014-nodes-call-providers-through-the-guarded-client.md) | Nodes build provider requests themselves and send them through `ctx.http`, not through provider SDKs | Request shapes are ours to keep current with each provider's API. In return every call gets the same SSRF guard, redaction, tracing, retry classification and pacing. |
| [0015](adr/0015-google-service-accounts-not-oauth.md) | Google access uses service-account keys, not OAuth sign-in | Each sheet must be shared with the service account. Personal Gmail is read through IMAP app passwords instead. |
| [0016](adr/0016-hosted-preview-pages-render-neon.md) | A hosted preview: Pages serves the SPA and forwards `/api` and `/hooks` to Render with a shared secret, behind Cloudflare Access; Neon holds the database | Free plans sleep, there are no backups, and the configuration lives in three dashboards. |
| [0017](adr/0017-hosted-preview-one-workspace-per-access-email.md) | On the hosted preview the API checks the Cloudflare Access token and gives each signed-in email its own Workspace | No sharing between people; Workspaces are never deleted. |
| [0018](adr/0018-hosted-preview-per-workspace-quotas.md) | On the hosted preview each Workspace has quotas on Runs per hour, Steps per minute, Workflows, Credentials and Trigger frequency; unset locally | The values are one guess for all Workspaces; many email addresses get many shares. |

Notable decisions from the ticket record, which the ADRs do not cover:

- **The run deadline starts at Admission** (ticket 27). A Run held at the cap would otherwise time out before it ran. `engine-design.md` still describes the creation-time deadline.
- **Drafts save even when invalid** (ticket 43). Publish and Run creation still validate.
- **A failed root Run's error workflow that cannot fire leaves a warning on the failed Run,** rather than dropping silently (ticket 29).
- **Own cron parser** (`domain/cron.py`), with no dependency (ticket 36).
- **Webhook tokens are stored in plaintext** (ticket 34), because they are URL capabilities and they are hidden from viewers. The trade-off is a readable token in the database.
- **Lineage keys are `uuid5(parent lineage, item_index)`** for Loop and Sub-workflow children, so a Replay reproduces them (ticket 52).
- **Child depth counts from the Root Run** (ticket 51). Bodies nest up to three levels.
- **The Workflow lock is `FOR NO KEY UPDATE`** everywhere, to avoid a deadlock with foreign-key checks (ticket 27).

### Where the code differs from the spec or from `engine-design.md`

These are the differences found while writing this doc. Each was checked against the code on 2026-12-06.

- **Run deadline.** The spec starts it at creation. The code starts it at Admission (ticket 27). `engine-design.md` ("Run creation") still says `deadline_at = now + run_timeout_s` at creation, and that its `deadline_at` is `NOT NULL`. The migration made it nullable (`0016_admission.py`).
- **Scheduler interval.** The spec enforces timeouts every 5 s. The code runs the tick every 1 s (`SCHEDULER_INTERVAL_S`).
- **Lapsed lease.** The spec moves a lapsed `running` Step to `queued`. The claim re-takes it as `running` under a new lease (`_CLAIM_SQL`).
- **Waiting Steps.** The spec's transitions show `waiting` to `queued` only. A due timer is claimed directly from `waiting` to `running`.
- **Connection budget.** The spec says "a pool of at most 5 plus 1 LISTEN". The code opens two engines of up to 20 connections each in `all` (pool 10, overflow 10), and up to two LISTEN connections. Section 2.1 gives the count.
- **Job kinds.** The spec lists four Job kinds. The code has five: it adds `loop_refill`.

## 11. What changes at 100× scale

The numbers in this section are arithmetic on the measurements in section 9, not new measurements. The 100× figures are projections.

**The first limit is the per-process worker, then the shared host.** One worker measured 63 to 77 Steps per second. At 100× that is roughly 6,300 to 7,700 Steps per second, which is about 100 worker processes at the measured per-worker rate. The 4-worker rows already flatten at about 120 to 130 Steps per second on 4 CPUs shared with Postgres, so the database and the CPUs would be the limit before the worker is. What replaces the single `all` process is `AW_ROLE=worker` replicas with their own pools, behind a database that has the CPU for the writes.

**Each Step writes many rows, and the Run row is the hot spot.** A Step's claim updates `step_runs`, and begin_attempt, completion and propagation each lock the Run row and write `step_attempts` and `run_events`. Completions of one Run serialize on its lock (ADR-0002). For a single large Run this is the limit, and it is independent of how many Workspaces there are.

**The claim is one query.** It has no Workspace sort, so its cost follows the due Steps and their index, not the number of Workspaces. The 1.34 ms and 1.68 ms figures in section 9 are for the earlier claim. The current claim has not been measured at scale. If it becomes the bottleneck, the candidate is an index on due Steps.

**Postgres as the queue.** This is the design's deliberate ceiling ([ADR-0001](adr/0001-postgres-is-the-queue.md)). Two costs grow with load: vacuum and index maintenance on `step_runs`, which is updated several times per Step, and the partial indexes on `queued`, `waiting` and `running`. A broker would move the queue out of these tables. The design keeps the queue in Postgres because it removes the dual write, and it accepts this cost.

**LISTEN and NOTIFY.** `step_ready` is one channel with an empty payload. Each commit that queues a Step wakes every idle worker, and each woken worker tries a claim. At 100× the wake-ups multiply by the number of workers. The fallback poll (5 s) bounds the delay when a notification is lost, but it does not reduce the storm. Two more constraints apply. LISTEN needs a session connection, so it cannot sit behind a transaction-mode pooler, and each process holds one such connection. The fix is to keep LISTEN on direct connections and batch wake-ups per Workspace or per tick.

**Event log growth.** `run_events` gets one row per Step status change, plus up to 200 log lines per Attempt of 2 KB each. Retention deletes finished Runs after `RETENTION_DAYS` (30 by default), in batches of `prune_batch_size`. At 100× the event volume, the table, its indexes and the vacuum work grow in proportion. With no space guard, the table grows until retention or the disk stops it. Partitioning `run_events` by time is the fix, and it is out of scope in the spec. Moving the timeline out of Postgres is the other option.

**The Jobs table.** Every cancelled Child Run, Loop refill and poll adds a Job row. Finished Jobs older than 7 days are pruned hourly (section 6.7), which keeps the table bounded by the rate of recent work rather than its total. At 100× the Job rate, the prune batch size (1,000 rows per transaction by default) becomes the limit on how fast old Jobs are removed.

**Webhook intake.** There is no per-Trigger limit now (section 8.6). Intake is limited by the API process's pool: at 100 Triggers and 32 clients the measured p50 was 392 ms with the earlier pool of 5, which is queueing in the pool (Little's law). At 100× the intake needs more API processes, each with its own pool. A global intake limit, or a queue in front of the API, would keep the total bounded.

**SSE connections per process.** Each stream is an open HTTP connection and a task. The API process holds one LISTEN connection on `run_events` and fans each notification out to its streams. Nothing caps the streams per process now, so memory grows with the open streams. At 100× the number of streams, a limit has to be shared across processes, or the streams have to move to a gateway.

**Connections.** A single `all` process can open up to 40 pooled connections plus two LISTEN connections (section 2.1). Each additional process needs its own pools, and Postgres's `max_connections` has to cover all of them. Request traffic can go through a transaction-mode pooler, because the tenant setting is transaction-local (ADR-0005). The LISTEN connections and the advisory-lock-like patterns cannot.

**Summary of what to change first.** In order: split `all` into API and worker processes with their own pools, keep LISTEN on direct connections, and partition `run_events`. Each step is independent, and each is a change the design already allows: the roles and the `AW_ROLE` split are in place.
