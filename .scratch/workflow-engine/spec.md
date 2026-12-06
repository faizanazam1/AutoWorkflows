# Spec: AutoWorkflows workflow orchestration engine

Status: ready-for-agent

Vocabulary follows `GLOSSARY.md`. Architectural decisions are recorded in `docs/adr/0001`–`0010`. This spec does not repeat their reasoning; it references them.

## Problem Statement

I'm a CS graduate who has used Airflow and wants a portfolio project that proves backend reliability engineering, not CRUD. The proof needs two things:
- **A clickable demo.** Recruiters and interviewers must be able to see a working workflow tool without signing up or installing anything.
- **Evidence the guarantees hold.** Engineers reviewing it must be able to confirm that queues, retries, idempotency, crash recovery, parallel graph execution, tenant isolation and secret handling actually work.

On the user side, people who automate across web services (webhooks, schedules, HTTP APIs, Discord, email) need workflows that:
- don't silently drop or duplicate work when something crashes or an API fails
- show exactly what happened in each Step
- can be replayed from the point of failure

Everything must run at $0 on free tiers.

## Solution

AutoWorkflows is a hosted, multi-tenant workflow tool. Users build Workflows in a visual editor as graphs of Nodes (HTTP, Transform, Condition, Delay, Wait, Approval, Loop, Sub-workflow, Email, Discord) and Publish them as immutable Workflow Versions.

Triggers start Runs: webhook, cron schedule, polling, or manual. A durable engine executes each Run as Steps. The engine is built on Postgres alone: the queue, the leases and the clock all live in the database (ADR-0001, ADR-0008). It provides:
- at-least-once execution, made effectively-once where providers allow it through idempotency keys
- retries with backoff and error classification
- branching with trigger rules evaluated over Edge states (ADR-0003)
- Error edges and a Workspace error workflow
- durable waits and Approvals
- Loops and Sub-workflows as Child Runs
- Cancellation, Replay and Re-run
- per-Step live logs over SSE

Isolation and protection:
- Workspaces are isolated by Row-Level Security plus composite tenant foreign keys (ADR-0005).
- Credentials are encrypted.
- Outbound HTTP is SSRF-guarded.
- Quotas and fair scheduling stop one tenant harming others.

Recruiters click **Try the demo** and get a pre-loaded Guest Workspace. Engineers can clone the repo, run it locally with one command, and run the fault-injection suite themselves (ADR-0010). A design doc maps every guarantee to the test that proves it, and states where each guarantee stops.

## User Stories

### Demo and onboarding
1. As a recruiter, I want a one-click "Try the demo" button, so that I can see the product without creating an account.
2. As a recruiter, I want my Guest Workspace to come with sample Workflows, so that I can run something meaningful immediately.
3. As a recruiter, I want to start a sample Workflow and watch its Steps finish live, so that I understand what the engine does in under a minute.
4. As a guest, I want my Guest Workspace kept while I'm active and deleted 24 hours after my last activity, so that demo data doesn't build up.
5. As a guest who likes the product, I want to claim my Guest Workspace by signing up, so that I keep what I built.
6. As a visitor, I want to sign up with email and password and verify my email, so that I can have a permanent Workspace.
7. As a user, I want to reset a forgotten password through a one-time emailed link, valid for 30 minutes, so that I can regain access.
8. As a user, I want sessions that last 14 days and renew while I use them, so that I'm not logged out constantly.
9. As a user, I want "log out everywhere", which also happens automatically when I change my password, so that a stolen session can be killed.
10. As a user, I want repeated failed logins rate-limited, with a message that doesn't reveal whether the email exists, so that my account can't be brute-forced or enumerated.

### Building Workflows
11. As a Workflow author, I want to build a Workflow visually by placing Nodes and drawing Edges, so that I don't have to write JSON.
12. As a Workflow author, I want every Node's config form generated automatically from its type, so that every Node type is editable in a consistent way.
13. As a Workflow author, I want Template fields with autocomplete over the outputs of upstream Steps, so that I can wire data between Nodes without guessing paths.
14. As a Workflow author, I want a live preview of a Template or Expression against sample data, so that I can see its result before running.
15. As a Workflow author, I want my edits autosaved to a Draft, so that I never lose work and never affect live Runs.
16. As a Workflow author, I want to Publish the Draft as a new immutable Workflow Version, so that Triggers fire exactly what I reviewed.
17. As a Workflow author, I want all validation errors returned together, each pointing at the Node or Edge at fault, so that I can fix everything in one pass.
18. As a Workflow author, I want saving rejected when the graph has a cycle, an unknown Node type, invalid config, a missing port, a duplicate key, or a Template referencing a non-ancestor, so that broken Workflows never get published.
19. As a Workflow author, I want each Node to have a stable Node key, separate from its display name, so that renaming the label doesn't break references.
20. As a Workflow author, I want the editor to rewrite every Template reference when I change a Node key, so that renaming a key is safe.
21. As a Workflow author, I want to start a Test Run of my Draft from the editor, so that I can try changes before publishing.
22. As a Workflow author, I want to see a Workflow's version history and roll back by re-publishing an older version, so that a bad change is easy to undo.
23. As a Workflow author, I want to enable or disable a Workflow, so that I can pause its Triggers without deleting it.
24. As a Workflow author, I want deleting a Workflow to archive it while in-progress Runs finish, so that deletion never corrupts a Run.
25. As a Workflow author, I want a Workflow-level concurrency cap set to queue or drop extra Runs, so that overlapping cron Runs don't pile up.
26. As a Workflow author, I want a per-Workflow Run timeout (default 24 h, max 7 d), so that stuck Runs end.

### Graph semantics
27. As a Workflow author, I want a Condition Node with `true`/`false` ports, so that I can branch.
28. As a Workflow author, I want branches that merge again to continue after whichever branch ran, so that a Condition followed by a merge just works.
29. As a Workflow author, I want parallel branches to run concurrently and a merge Node to run once after its upstream Steps finish, so that fan-out/fan-in workflows are fast and correct.
30. As a Workflow author, I want to choose a Node's trigger rule (`none_failed_min_one_success` by default, or `all_success`, `all_done`, `one_success`), so that I control when a merge runs.
31. As a Workflow author, I want Steps downstream of an untaken branch marked Skipped, and Steps downstream of an Unhandled failure marked Upstream failed, so that the Run's timeline explains why something didn't run.
32. As a Workflow author, I want to connect a Node's `error` port to a fallback path, so that a failure is handled instead of failing the Run.
33. As a Workflow author, I want a "continue on error" shortcut in the editor, so that I can let a Workflow proceed past a non-critical failure without wiring it by hand.
34. As a Workflow author, I want a reference to a Step that never ran to evaluate to null, so that I can pick whichever merged branch produced output.
35. As a Workflow author, I want a Run to fail if any Step has an Unhandled failure, even when later cleanup Steps succeed, so that failures are never hidden.
36. As a Workflow author, I want independent branches to keep running after a failure elsewhere, so that unrelated work still completes.

### Node types
37. As a Workflow author, I want an HTTP Node with method, URL, headers, body, a credential and a `select` expression, so that I can call any API and keep only the fields I need.
38. As a Workflow author, I want to choose whether a non-2xx HTTP response fails the Step or succeeds with the status in its output, so that I can branch on 404 without an Error edge.
39. As a Workflow author, I want a Transform Node that reshapes data with JSONata, so that I can map, filter, group and format without writing code.
40. As a Workflow author, I want a Delay Node, so that a Workflow can wait minutes or days without tying up a worker.
41. As a Workflow author, I want a Wait-for-webhook Node that exposes a one-time resume URL, so that an external system can continue my Run later.
42. As a Workflow author, I want an Approval Node with `approved`/`rejected` ports, so that a person can gate a risky action.
43. As a Workspace editor, I want a "Pending approvals" list where I approve or reject with a comment, so that approvals are quick and recorded.
44. As a Workflow author, I want waits and Approvals to accept an optional timeout that routes to the error port, so that a Run doesn't wait forever.
45. As a Workflow author, I want a Loop Node that runs a Body Workflow once per item with a concurrency limit, so that I can process lists in parallel safely.
46. As a Workflow author, I want Loop results collected in item order as `{item_index, ok, output | error}`, or just counts, so that I get either the data or a summary.
47. As a Workflow author, I want to choose `continue` or `fail_fast` for Loop failures, so that one bad item does or doesn't stop the rest, as I decide.
48. As a Workflow author, I want a Sub-workflow Node that runs another Workflow with explicit input and returns its Workflow output, so that I can reuse logic.
49. As a Workflow author, I want Body Workflows pinned to the version that was active when I published the parent, so that Runs and Replays are reproducible.
50. As a Workflow author, I want a banner telling me a Body Workflow has a newer version, so that I know to republish the parent.
51. As a Workflow author, I want an Email Node that sends to my own verified address, so that I can notify myself.
52. As a Workflow author, I want a Discord Node that posts through a webhook stored as a credential, so that I can notify a channel without exposing the URL.

### Triggers
53. As a Workflow author, I want a unique webhook URL per Trigger that I can rotate, so that I control who can start my Workflow.
54. As a Workflow author, I want optional HMAC signature verification configurable for the GitHub, Stripe, Slack and Shopify formats, so that only genuine senders start Runs.
55. As an external system, I want a webhook call to return 202 with the Run id immediately, so that I'm not held up while the Workflow runs.
56. As an external system, I want resending the same idempotency key to return the original Run id rather than starting a second Run, so that my retries are safe.
57. As an external system, I want a 409 when I reuse an idempotency key with a different body, so that mistakes are visible.
58. As a Workflow author, I want to name the header that carries the provider's delivery id (such as `X-GitHub-Delivery`) as the idempotency key, so that provider retries are deduplicated.
59. As an external system, I want 410 for a disabled or archived Workflow, 404 for an unknown token, 413 for payloads over 1 MB and 415 for unsupported content types, so that failures are clear.
60. As a Workflow author, I want cron Triggers with an IANA timezone and correct DST behaviour, so that schedules fire at the local time I mean.
61. As a Workflow author, I want missed cron fires during downtime collapsed into one catch-up Run within a 1-hour grace period, so that an outage doesn't cause a burst of Runs.
62. As a Workflow author, I want polling Triggers that start one Run per new item, so that I can react to APIs that don't offer webhooks.
63. As a Workflow author, I want the first poll to record existing items without starting Runs, so that enabling a poller doesn't flood me with old items.
64. As a Workflow author, I want a polling Trigger disabled automatically after 10 consecutive failures, with the reason shown, so that a broken poller doesn't fail forever unseen.
65. As a Workflow author, I want to start a Run manually with a JSON payload, so that I can test or run a Workflow on demand.

### Running, observing and recovering
66. As a Workflow author, I want a Run history listing every Run with its status, Trigger and duration, so that I can see what happened.
67. As a Workflow author, I want a Run timeline of status changes and log lines for each Step and Attempt, so that I can debug a failure.
68. As a Workflow author, I want the timeline to update live, and to pick up where it left off after a disconnect, so that I can watch Runs as they happen.
69. As a Workflow author, I want each Step's resolved input and output shown with secrets scrubbed, so that I can debug data without leaking credentials.
70. As a Workflow author, I want transient failures (timeouts, 5xx, 429, connection errors) retried automatically with backoff, so that blips don't fail my Workflow.
71. As a Workflow author, I want permanent failures (4xx, invalid config, template errors, missing credentials) failed immediately without retries, so that I'm told right away.
72. As a Workflow author, I want per-Node retry settings (attempts, base delay, cap), so that I can tune for a fragile API.
73. As a Workflow author, I want `Retry-After` honoured, so that I respect rate-limited APIs.
74. As a Workflow author, I want Steps throttled by outbound rate limits deferred rather than failed or charged a retry, so that rate limits never cost me Attempts.
75. As a Workflow author, I want to cancel a running Run, so that I can stop a mistake.
76. As a Workflow author, I want Cancellation to also stop its Child Runs, so that a cancelled Loop doesn't keep running.
77. As a Workflow author, I want to Replay a failed Run from the failed Step, reusing upstream outputs, so that I don't repeat side effects that already succeeded.
78. As a Workflow author, I want a Replay to reuse the original idempotency keys, so that a request that actually landed isn't duplicated.
79. As a Workflow author, I want to Re-run a Run on the current version with the same trigger payload, so that I can check a fix.
80. As a Workspace owner, I want a Dead-letter queue view of failed Runs that haven't been replayed, so that nothing falls through the cracks.
81. As a Workspace owner, I want to name an Error workflow that receives details of every failed Root Run, so that I'm alerted to failures.
82. As a Workspace owner, I want the Error workflow fired once per failed Root Run, never for Child Runs or for its own failures, so that alerts don't snowball.

### Security, credentials and tenancy
83. As a Workspace owner, I want to store credentials (bearer, header, basic, query param, Discord webhook) encrypted and write-only, so that secrets never come back out.
84. As a Workspace owner, I want Templates to have no way to read credentials, so that a secret can't end up in an output.
85. As a Workspace owner, I want secrets scrubbed from logs, errors, inputs and outputs, including their base64 and URL-encoded forms, so that nothing leaks by accident.
86. As a Workspace owner, I want deleting a credential to show which Workflows use it, so that I understand the impact.
87. As a Workspace owner, I want API keys with editor or viewer roles, shown once and revocable, so that scripts can use the REST API safely.
88. As a user, I want certainty that no other Workspace can read or reference my data, so that I can trust the service.
89. As a Workspace owner, I want an audit log of publishes, credential changes, API key changes, settings changes, Cancellations, Replays and Approvals, so that I know who changed what.
90. As a Workspace owner, I want a clear 429 naming the exhausted quota and when it resets, so that limits are understandable.

### Operating the service (the author)
91. As the operator, I want outbound HTTP blocked from private, loopback, link-local, metadata and reserved addresses, re-checked on every redirect, so that the demo can't be used to attack internal networks.
92. As the operator, I want per-Workspace quotas on Runs, Steps, HTTP calls, emails, Discord posts, webhook intake, Workflows and Nodes, so that abuse is limited.
93. As the operator, I want fair round-robin scheduling with a per-Workspace running cap, so that one noisy tenant can't starve others.
94. As the operator, I want 50 emails a day reserved for account email (verification and password reset), so that a busy Workspace can't block sign-ups.
95. As the operator, I want finished Runs pruned after 7 days, and a guard that tightens retention at 70% of the storage budget and rejects new Runs at 90%, so that the free database never fills up.
96. As the operator, I want the app to refuse to start if its encryption keys can't decrypt a canary, so that a bad deploy config can't corrupt credentials.
97. As the operator, I want credentials re-encrypted under a new key by a background Job, so that I can rotate keys.
98. As the operator, I want traces with one trace per Run and one span per Attempt, plus low-cardinality metrics exported to a free observability backend, so that I can see the engine's health.
99. As the operator, I want structured JSON logs carrying Run, Step, Attempt and trace ids, so that I can correlate problems.
100. As the operator, I want a redeploy to drain in-flight Steps for 25 seconds and recover the rest through lease expiry, so that deploys are safe.
101. As the operator, I want the whole app (API, worker, scheduler loop and frontend) to run as one process within about 500 MB, so that it fits the free host.

### Evaluating the code
102. As an interviewer, I want to clone the repo and run it with one command and no setup, so that I can evaluate it locally.
103. As an interviewer, I want one command to run the unit, integration and fault-injection suites, so that I can verify the reliability claims myself.
104. As an interviewer, I want a design doc that maps each guarantee to its mechanism, its gap and the test that proves it, so that I can judge the engineering quickly.
105. As an interviewer, I want ADRs explaining the surprising decisions, so that I understand the trade-offs.
106. As an interviewer, I want a local observability profile with dashboards and traces, so that I can see what the free deployment can't host.

## Implementation Decisions

### Architecture and process model
- **One Python codebase and one image.** `AW_ROLE` chooses `all` (production), `api` or `worker`. In `all`, uvicorn runs a single process, and the worker and scheduler loops run as background tasks in the same event loop.
- **Every worker process runs the scheduler loop.** There is no singleton (ADR-0004).
- **The React SPA is served by FastAPI on the same origin** as `/api`, `/hooks` and SSE (ADR-0006).
- **Fully async:** asyncpg with SQLAlchemy 2.0 async, and httpx.
- **Production budget:** `WORKER_CONCURRENCY=4`, a database pool of at most 5 plus 1 dedicated LISTEN connection, an expression thread pool of 4. Postgres runs with `max_connections=20`, `shared_buffers=64MB` and `work_mem=2MB`. Idle and loaded RSS are measured in M0 before these numbers are final.
- **Graceful shutdown:** on SIGTERM, stop claiming, wait up to 25 s for in-flight Steps, then exit. Lease expiry recovers anything left.
- **Deployment:**
  - One Oracle Cloud Always Free VM running the image, Postgres 17 and Caddy (`deploy/compose.prod.yml`, ADR-0011). Railway's Hobby plan is the documented paid alternative. (Originally: Railway free plan, with Render web + Aiven Postgres as fallback; changed at deploy time, see below.)
  - Self-hosting is not supported (ADR-0010).
  - All configuration comes from environment variables.
  - There is no "demo mode": the limits below are the only limits, tunable through env vars but never unlimited.

### Modules
- **domain:** pure, no I/O. Graph model, validation, Edge-state and trigger-rule evaluation, retry policy and backoff, error classification, cron evaluation.
- **engine:** queue and claim, Step and Run transitions, Admission, the scheduler loop, the worker runtime, Jobs. It is the only user of the `aw_engine` database role.
- **nodes:** one module per Node type. Each depends only on domain and the node SDK.
- **triggers:** webhook intake, cron, polling.
- **api:** FastAPI routers and schemas. Uses the `aw_api` role.
- **infra:** database, crypto, SSRF-guarded HTTP client, rate limits, settings, telemetry, Expressions.
- **frontend:** React, TS strict, Vite, TanStack Query, React Flow, react-jsonschema-form, Biome.
- **Import rules** are enforced by import-linter: domain imports nothing from the project; api and engine don't import each other; nodes use only domain plus the SDK.

### Node plugin interface
- Each Node type declares:
  - `type` and `version`
  - a Pydantic `Config` model (it produces JSON Schema for the editor and validation at save)
  - its `ports`; `error` is implicit
  - `default_retry`
  - an optional `rate_limit_key` derived from config
  - an async `execute(ctx, config)`
- `execute` returns exactly one of:
  - `Complete(output, port)`
  - `Fail(error, retryable)`
  - `Suspend(wake_at?, resume_token?, spawn_children?)`
- A resumed Step calls `execute` again, with `ctx.resume = {reason: timer | event | children_done | timeout, payload}`.
- The `StepContext` provides:
  - `resume`
  - `credentials.get(id)` (read under RLS)
  - the SSRF-guarded `http` client
  - `log`
  - `idempotency_key`
  - `side_effect(key)` for non-idempotent sends
  - `spawn_children`
- Executors never touch the database or the clock directly.
- Node types live in an in-code registry. There are 10: HTTP, Transform, Condition, Delay, Wait, Approval, Loop, Sub-workflow, Email, Discord. Wait and Approval can share one module.

### Step and Run state machines
- **Step statuses:** `pending`, `queued`, `running`, `waiting`, `succeeded`, `failed`, `skipped`, `upstream_failed`, `cancelled`. There is no `dead` and no `aggregating`.
- **Step transitions:**
  - `pending` → `queued` | `skipped` | `upstream_failed` | `cancelled`
  - `queued` → `running` | `cancelled`
  - `running` → `succeeded` | `failed` | `waiting` | `queued` (retry, Deferral or lease expiry) | `cancelled`
  - `waiting` → `queued` | `cancelled`
- **Run statuses:** `queued` (before Admission), `running`, `succeeded`, `failed`, `cancelled`. A timeout is `failed` with `failure_reason = timeout`.
- **A Run fails** if and only if at least one Step has an Unhandled failure. There is no fail-fast: independent branches finish first.
- **Every Step transition takes the Run row lock first.** A `pending_steps` counter on the Run finalizes it at 0 (ADR-0002).
- **Across Runs, locks are taken child → parent only.** Child Runs are created lazily, and Cancellation fans out downward through `cancel_run` Jobs.
- **Completion is fenced on a per-claim `lease_id`,** not on `attempt` (ADR-0002).

### Queue, leases and claiming
- `step_runs` is the queue (ADR-0001). A separate `jobs` table, using the same Queue interface and lease mechanics, holds system Jobs: `cancel_run`, `poll_trigger`, `reencrypt_credentials`, `prune`. Workers drain Steps before Jobs.
- **One claim query** picks up all three cases with `FOR UPDATE SKIP LOCKED`:
  - `queued` Steps that are due
  - `waiting` Steps whose `available_at` (timer or timeout) has passed
  - `running` Steps whose lease has expired
- **Fair scheduling:** round-robin across Workspaces using a LATERAL per-Workspace pick, ordered by `last_claimed_at`. A Workspace is only eligible while `running_steps < max_running_steps` (default 3). The scheduler loop corrects counter drift every minute. Before relying on SKIP LOCKED inside LATERAL, spike it.
- **Leases:** 30 s, renewed by a heartbeat every 10 s. Per-Node execution timeout: default 30 s, maximum 5 min. An expired lease counts as an Attempt (`lease_expired`).
- **Wake-up:** a NOTIFY `step_ready` is sent on commit. Workers LISTEN, and fall back to sleeping until the earlier of the next known `available_at` and 5 s.
- **An Attempt begins when the executor is invoked.** An outbound rate-limit check happens first. If the bucket is empty, the Step is deferred back to `queued` at the refill time, with no Attempt and no retry budget used. A `deferrals` counter is visible in the UI.
- **Clock:** every time comparison in SQL uses `app_now()` (ADR-0008). A CI lint check rejects `now()` and `CURRENT_TIMESTAMP`.

### Graph model, Edge states and trigger rules
- **Graph JSON:**
  - `schema_version`
  - `nodes[]`: `key`, `type`, `type_version`, `name`, `config`, `retry`, `timeout_s`, `trigger_rule`, and `ui` position (ignored by the engine)
  - `edges[]`: `id`, `from`, `port`, `to`
- **Nodes have no input ports.** Data is pulled only through explicit references: `steps.<key>.output`, `trigger.*`, and a Wait Step's `resume_url`. Triggers live outside the graph, and every Root Node receives the trigger payload.
- **Edge states (ADR-0003):**
  - When a Step finishes, it emits exactly one port. Edges from that port become `fired`; its other edges become `skipped`.
  - An Unhandled failure makes all its outgoing edges `upstream_failed`.
  - Each finished edge decrements the target's `pending_deps`. At 0, the target's trigger rule is evaluated over its incoming Edge states (stored as a map on the target Step), and the target becomes `queued`, `skipped` or `upstream_failed`. That result spreads the same way.
- **Trigger rules:** `none_failed_min_one_success` (default), `all_success`, `all_done`, `one_success`.
- **Failure handling:** a failure is handled only through the `error` port, which emits `{error_class, message, attempt}` once retries are exhausted or the error is fatal. "Continue on error" is an editor shortcut that draws the edge.
- **Validation runs at save, at Publish and again at Run creation.** A graph is rejected unless:
  1. It has 1–100 Nodes (30 under the quota).
  2. Every key is unique and matches `[a-z0-9_]{1,40}`.
  3. `(type, type_version)` is known and its config is valid.
  4. Every Edge targets existing Nodes from a valid port.
  5. There are no duplicate Edges and no self-loops.
  6. It is acyclic.
  7. Every Template parses and references only ancestors.
  8. Every Body Workflow exists in the same Workspace, there are no reference cycles, and the depth is ≤ 3.
  9. Its JSON is ≤ 512 KB.
- **Validation errors** are returned together as `[{node_key?, edge_id?, path, code, message}]`.

### Versions, Admission and Workflow settings
- **Draft and Publish:**
  - Workflows have a mutable Draft. Publish creates an immutable Workflow Version and sets it active.
  - Rollback is publishing an older version again.
  - Test Runs snapshot the Draft into a hidden `kind=test` version, deduplicated by content hash.
  - Triggers fire only while the Workflow is enabled.
- **Archive:** Workflows are soft-deleted. Their Triggers stop at once, and in-progress Runs finish. Publishing a Workflow that references an archived Body Workflow is rejected.
- **Concurrency:** `max_concurrent_runs` (default unlimited) and `on_limit: queue | drop`.
  - Admission happens under the Workflow row lock. Lock order is Run → Workflow.
  - A queued Run is a single row until Admission inserts its Steps.
  - Finalizing a Run admits the oldest queued Run of the same Workflow.
- **Run timeout:** default 24 h, maximum 7 d. The clock starts when the Run is created. The scheduler loop enforces timeouts every 5 s.
- **Body Workflows:**
  - Their versions are pinned when the parent is published (ADR-0009).
  - Child Run trigger payload is `{item, index, input}`.
  - A child returns a value through its Workflow output Expression.
  - Child Runs ignore the Body Workflow's concurrency cap.
  - Child Runs count toward Steps per day, not Runs per day.
  - A Child Run's deadline is the earlier of the body's timeout and the parent's deadline.

### Retries and error classification
- **Default retry policy:** `max_attempts 4`, `base_delay 2 s`, `max_delay 5 min`, full jitter.
  - The per-Node maximum is 10 attempts.
  - Delay, Condition and Transform default to 1 attempt.
  - `Retry-After` is honoured as the larger of its value and the backoff. Above 15 min, the Step fails as `rate_limited_too_long`.
- **Retryable errors:**
  - connection refused or reset; DNS server failure; connect or read timeout
  - HTTP 408, 425, 429, 500, 502, 503, 504 and other 5xx
  - SMTP-style transient provider errors
  - `lease_expired`; Node execution timeout
  - unexpected exceptions
- **Fatal errors:**
  - invalid TLS certificate; NXDOMAIN; `ssrf_blocked`
  - HTTP 501, 505, other 4xx; more than 5 redirects
  - template or Expression errors (including `template_undefined`); config validation errors
  - `missing_credential`
  - `output_too_large`, `response_too_large`, `rate_limited_too_long`, `wait_timeout`
- **HTTP Node option:** `fail_on_status` (default true). When false, a non-2xx response is a success with the status in the output.
- **Known gap:** a read timeout on a POST is retried. If the provider ignores `Idempotency-Key`, the request can be duplicated. The design doc states this.

### Idempotency and side effects
- **Webhook intake** deduplicates only on an explicit key: the `Idempotency-Key` header or a header configured per Trigger. A duplicate with the same body hash returns 200 with the existing Run id; a mismatched body returns 409. Body-hash deduplication is opt-in. Keys live as long as the Run (`UNIQUE(workflow_id, idempotency_key)`).
- **Cron:** the key is `(trigger_id, fire_time)`, inserted in the same transaction that advances `next_fire_at`.
- **Polling:** the key is `poll:{trigger_id}:{key_hash}`.
- **Error workflow:** the key is `error:{run_id}`.
- **Outbound and side-effect keys** are `lineage_id:node_key[:item_index chain]`. They stay the same across Attempts and across Replays on the same version. A Re-run starts a new Lineage.
- **Email and Discord** use a `side_effects` row written before the send and updated after it. A crash between the two can still duplicate, and the design doc says so.

### Cancellation, Replay and Re-run
- **Cancellation** is one transaction under the Run lock:
  - The Run and every non-terminal Step become `cancelled`.
  - Running Steps lose their `lease_id`, so a late completion is fenced out.
  - Workers notice at their next heartbeat and cancel the task.
  - Child Runs are cancelled through `cancel_run` Jobs.
  - There is no `cancelling` status. A side effect already in flight may still happen.
  - The Error workflow doesn't fire for cancelled Runs.
- **Replay:**
  - A new Run on the original Workflow Version, with `replay_of_run_id` and `lineage_id`.
  - Steps not downstream of the replay point are copied as `succeeded`, with their outputs, Edge states and `reused_from_step_id`.
  - A Loop downstream of the replay point re-executes all its children, with the same Lineage keys.
- **Re-run:** a fresh Run on the current active version with the original trigger payload. It reuses nothing.
- **The Dead-letter queue** is a view: Unhandled failures in failed Runs that haven't been replayed.

### Durable waits, Loops and Sub-workflows
- **Delay** suspends with `wake_at`.
- **Wait:**
  - It suspends with a one-time Resume token (32 random bytes, stored hashed) and exposes `resume_url`.
  - `POST /hooks/resume/{token}` with a body of up to 1 MB resumes the Step, and the body becomes its output. A second call returns 409.
  - An optional timeout resumes the Step with `reason=timeout`, and it fails as `wait_timeout`.
- **Approval:**
  - Ports are `approved` and `rejected`.
  - Approvals are decided in the UI by an editor, and the decision and comment are recorded as Run events.
  - Timeouts behave like Wait.
  - There are no email links.
- **Loop:**
  - Items come from an Expression that must return an array of ≤ 100 items and ≤ 256 KB. Over that limit is a fatal error, never truncation.
  - Concurrency K defaults to 5, maximum 20.
  - The Step stores the items and `next_item_index`. Each finishing child inserts the next Child Run.
  - When the last child finishes, the Step resumes with `children_done` and aggregates.
  - `collect: true` gives an ordered list of `{item_index, ok, output | error}`. `collect: false` gives `{total, succeeded, failed}`.
  - Failure policy: `continue` (default) or `fail_fast`, which cancels the remaining children.
- **Sub-workflow** is the same mechanism with one child, and returns the child's Workflow output.

### Expressions and Templates
- **JSONata** on both sides (ADR-0007): `jsonata-python` ≥ 0.7.2 and the reference JS library.
  - Guardrails: `stack 200`, `timeout 200 ms`, `sequence 10000`, RE2 regex.
  - Evaluation runs in a bounded thread pool, never on the event loop.
  - Only features both libraries support are allowed: no `«…»` template strings.
- **Template rules:**
  - A field containing only `{{ expr }}` keeps the JSON type. Undefined becomes null.
  - Interpolation turns objects into compact JSON and null into an empty string. Undefined is the fatal error `template_undefined`, naming the path.
  - Templates are parsed at save.
  - Each field is resolved once per Attempt, and the scrubbed resolved input is stored.
  - Use `??` to default a missing value and `?:` to default a null or empty one. The editor warns about `&` on nullable values, because `"a" & null` gives `"anull"`.

### Data limits and storage
- **Size limits:**
  - Step output ≤ 256 KB (`output_too_large`).
  - HTTP response read limit 5 MB (`response_too_large`). The `select` expression is applied before the output limit.
  - Trigger payload ≤ 1 MB.
- **`run_events`** is an append-only table of `run_status`, `step_status` and `log` entries. It is both the timeline and the SSE source, and replaces a separate step-log table. Logs are capped at 200 lines per Attempt and 2 KB per line.
- **Retention:**
  - Finished Root Runs and everything under them are deleted by cascade after 7 days.
  - Guest Workspaces are cancelled and then deleted 24 h after last activity.
  - Seen keys for polling are kept for 30 days or the newest 10,000 per Trigger, whichever is smaller.
  - The hourly `prune` Job deletes in batches of 1,000.
  - Space guard: above 70% of `DB_STORAGE_BUDGET`, retention drops to 2 days and no new Guest Workspaces are created. Above 90%, new Runs get 503.
  - No partitioning and no backups (ADR-0010).
- **IDs** are UUIDv7, generated in the app.

### Triggers
- **Webhook:**
  - URL is `/hooks/{token}`, with a 32-byte base64url token. Rotation revokes the old token immediately.
  - Optional HMAC: secret stored as a credential, header, `sha256` or `sha1`, hex or base64, optional prefix, optional timestamp header with ±5 min tolerance. Computed over the raw body and compared in constant time.
  - Accepts POST and PUT with JSON, form or text bodies.
  - Inbound limit 60/min per Trigger.
  - Response codes:
    - 202 with the Run id on success
    - 200 for an idempotent replay
    - 409 for a key reused with a different body
    - 404 for an unknown token
    - 410 for a disabled or archived Workflow
    - 413 for a payload over 1 MB
    - 415 for an unsupported content type
    - 429 when rate-limited
  - No synchronous responses.
- **Cron:**
  - IANA timezone, default UTC.
  - A time skipped by DST doesn't fire; a time that occurs twice fires once.
  - Coalesced catch-up within a 1-hour `misfire_grace`.
  - Minimum interval 5 min.
  - Editing the expression recomputes `next_fire_at` from now.
  - Fired by the scheduler loop using SKIP LOCKED.
- **Polling:**
  - A `poll_trigger` Job makes the request through the HTTP executor, then extracts `items` and `dedupe_key` with Expressions.
  - A seen-set, not a cursor: insert keys with ON CONFLICT DO NOTHING RETURNING, then create one Run per new key in the same transaction.
  - The Baseline poll starts no Runs.
  - At most 50 Runs per poll.
  - Minimum interval 5 min.
  - Disabled automatically after 10 consecutive failures.
- **Manual:** a JSON payload from the UI or API, with an optional client-supplied idempotency key.

### Auth, API keys and API
- **Sessions:**
  - An opaque cookie (HttpOnly, Secure, SameSite=Lax) points at a sessions row.
  - 14 days, renewed on use.
  - "Log out everywhere" and password change delete all of the user's sessions.
  - CSRF protection: SameSite plus a required `X-Requested-With` header on mutations.
- **Passwords and accounts:**
  - argon2id.
  - Email verification before an address can be a send target.
  - Login limit: 5 failures per 15 min per (IP, email), with a generic message.
  - Password reset: a hashed one-time token, valid 30 min.
- **Guest Workspace:** created with no password, using a session only. It can be claimed by signing up, which keeps its data.
- **API keys:**
  - Format `aw_live_<prefix>_<secret>`, stored as SHA-256 and shown once.
  - Roles `editor` or `viewer`, scoped to one Workspace, for the REST API only.
- **Memberships:** the schema has owner, editor and viewer roles. The MVP UI supports a single owner.
- **REST API:**
  - Under `/api/v1`.
  - Cursor pagination over UUIDv7.
  - RFC 9457 problem+json errors, with a `code` field.
  - The TypeScript client is generated from OpenAPI (`openapi-typescript` + `openapi-fetch`), and CI checks it's up to date.
- **SSE for a Run:**
  - Event `id` is the `run_events` id, so reconnects resume with `Last-Event-ID`.
  - `: ping` every 15 s.
  - The server closes the stream every 4 min.
  - An `end` event is sent when the Run finishes.
  - At most 5 streams per Workspace.
  - Fed by NOTIFY `run_events` to the API process.

### Tenancy and isolation
- **RLS:**
  - Every tenant table has RLS enabled and forced, with a policy on `current_setting('app.workspace_id', true)`.
  - The setting is applied per transaction with `set_config(..., true)`.
  - A missing setting matches no rows: the check fails closed.
- **Roles:**
  - `aw_api` has RLS enforced. Executors that read tenant data also use it.
  - `aw_engine` has BYPASSRLS and is used only in engine.
  - Neither role owns tables (ADR-0005).
- **Composite tenant foreign keys** everywhere: every tenant table has `UNIQUE (workspace_id, id)`.
- **Audit log** entries are written in the same transaction as the change, for:
  - publish, rollback, enable or disable
  - credential changes
  - API key changes
  - Trigger token rotation
  - settings changes
  - Cancellation, Replay, Re-run
  - Approval decisions

### Secrets
- **Encryption:** AES-256-GCM with a fresh 96-bit nonce. AAD is `workspace_id || credential_id`.
- **Keyring:** `SECRET_KEYS="vN:<b64>,…"`. The first key encrypts; all keys decrypt.
  - `reencrypt_credentials` migrates rows to the newest key.
  - An old key is removed once no rows still use it.
  - A canary decryption at startup.
- **Binding:** credentials are referenced only through typed config fields, never through Templates. The API treats them as write-only.
- **Redaction:** a per-Step redactor scrubs raw, base64 and URL-encoded secret values from logs, errors, stored input and output.

### Outbound integrations and protection
- **SSRF guard:**
  - An httpx transport that resolves DNS itself, checks every address, and connects to the checked IP with the original Host and SNI.
  - Schemes http and https only; ports 80 and 443 only.
  - Blocked ranges:
    - IPv4: 0/8, 10/8, 100.64/10, 127/8, 169.254/16, 172.16/12, 192.168/16, 198.18/15, 224/4, 240/4, broadcast
    - IPv6: ::1, ::, fc00::/7, fe80::/10, ff00::/8, 64:ff9b::/96
    - IPv4-mapped addresses are unwrapped and checked.
  - Redirects are followed by hand, at most 5, each re-checked.
  - The strict policy can't be loosened by configuration. Only test fixtures can inject an allowlist (ADR-0010).
- **Email:**
  - Sent through an `EmailSender` interface. The Brevo HTTPS API is the only production backend (Railway blocks SMTP). A console/Mailpit backend is used in tests and when no key is set.
  - From is the platform sender, with Reply-To set.
  - Platform budget 300/day: 250/day for Workflow emails, 50/day reserved for account emails.
- **Discord:** the webhook URL is a credential. `retry_after` on 429 is honoured.
- **Quotas per Workspace** (tunable through env vars, never unlimited):

  | Limit | Value |
  |---|---|
  | Workflows | 10 |
  | Nodes per Workflow | 30 |
  | Runs per day | 200 |
  | Steps per day | 2,000 |
  | Outbound HTTP | 30/min |
  | Emails | 10/day, only to the verified address |
  | Discord | 20/min |
  | Webhook intake | 60/min |
  | Cron and polling minimum interval | 5 min |
  | Loop items | 100 |
  | Run timeout | 7 d max |

  An exhausted daily quota rejects new Runs with a 429 that names the quota and when it resets. Steps already running finish.
- **Error workflow:** a Workspace setting `error_workflow_id`. When a Root Run finishes as failed, the same transaction creates a Run of the error workflow with the payload `{run_id, workflow{id, name, version}, failure_reason, failed_steps[{key, error_class, message}], run_url}`. It never fires for Runs of the error workflow itself. It counts against quotas; if a quota is exhausted, that's logged as a Run event.

### Observability
- **Tracing:**
  - `trace_id = run_id`.
  - The Root Run's span has an id derived from the Run id, and is emitted when the Run finishes with explicit start and end times.
  - Each Attempt is a span emitted as it ends.
  - Child Runs join the root trace under the Loop or Sub-workflow Step's span.
  - A custom IdGenerator is needed. Spike it in M2.
- **Metrics:**
  - `steps_claimed_total`
  - `step_queue_lag_seconds`
  - `step_duration_seconds{node_type,outcome}`
  - `attempts_total{node_type,error_class}`
  - `lease_expired_total`
  - `deferrals_total`
  - `runs_finished_total{status}`
  - `queue_depth{status}`
  - No Workspace or Workflow labels.
- **Exporters:** OTLP configured only through `OTEL_*` env vars. Production sends to Grafana Cloud Free. Local compose has an opt-in `observability` profile.
- **Logs:** JSON to stdout, carrying `run_id`, `step_id`, `attempt` and `trace_id`.

### Frontend
- Node config forms are generated from each Node type's JSON Schema with react-jsonschema-form, plus three custom widgets: a Template field (autocomplete and live preview), a credential picker, and a Body Workflow picker.
- Hand-written forms are allowed only for Condition.
- The visual editor milestone has a fixed 3-week limit. Whatever doesn't fit is cut.

### Tooling
- Python 3.12, uv, ruff, pyright (strict in domain and engine), pre-commit, Alembic, Postgres 17.
- The repo is public with no license. The README allows cloning and running locally to evaluate it, and states that production self-hosting is not supported.

### Milestones
Each milestone is done only when:
- its exit criteria are tested and green in CI
- it is deployed with RSS within budget
- its ADRs and the glossary are updated
- its section of the design doc is written

| # | Milestone | Scope |
|---|---|---|
| M0 | Walking skeleton | FastAPI, Postgres 17, Alembic and CI. Deployed to Railway with the SPA on the same origin. RSS measured. |
| M1 | Tenancy and auth | Workspaces, sessions, the Guest Workspace, the two roles and RLS, composite foreign keys, the catalog and cross-tenant tests, `app_now()`, the audit log. |
| M2 | Headless linear engine | Graph schema and validation, Draft and Publish, Runs and Admission, queue, claim and fencing, `run_events` and SSE, the manual Trigger, HTTP with the SSRF guard, Transform, JSONata and the golden corpus, failpoints, the tracing spike. |
| M3 | Graph semantics | Ports, Edge states, trigger rules, Condition, Error edges, Hypothesis invariants. |
| M4 | Reliability | Lease expiry, the retry table, Cancellation, Replay and Re-run, idempotency, timeouts, the error workflow, the fault suite green. |
| M5 | Integrations and protection | Credentials, webhook and HMAC, cron, Discord, Email, rate limits and Deferral, quotas, the space guard, fair scheduling, concurrency caps. |
| M6 | Visual editor (3 weeks) | React Flow, generated forms, run history and timeline, Test Runs, the guest demo flow. **This is the MVP, and the public link goes live.** |
| M7 | Durable execution | Delay, Wait, Approval, Loop, Sub-workflow. |
| M8 | Polling and the rest of Tier 1 | Polling Triggers; version history and rollback UI. |
| M9 | Shipping | Dashboards, load and noisy-tenant tests, the finished design doc. |

## Testing Decisions

- **What makes a good test:** it acts only through behaviour a user or an external system can see, and asserts on observable results: API responses, Run and Step statuses, Run events, what was sent to the fake external endpoints, and data visible through the API. Tests never call internal functions such as the claim query or the transition helpers, and never mock the database. If an internal detail matters, it has to show up in observable behaviour. There are no sleeps: time moves only through the fake database clock.

- **Seam A: the API plus the engine harness. This is the main seam and covers almost all behaviour.**
  - Tests drive the REST API, webhook endpoints and resume URLs with FastAPI's test client, against a real Postgres 17 (testcontainers, with a cloned database per test) using the real `aw_api` and `aw_engine` roles.
  - The harness provides:
    - `run_until_idle()`: an in-process worker drains Steps and Jobs and runs scheduler ticks until nothing is runnable.
    - `advance_time()`: sets `app.fake_now`.
    - A scripted external HTTP server for status sequences, timeouts, `Retry-After`, dropped connections, and redirects to blocked addresses. It is allowed through the SSRF policy injected by the test fixture.
    - A recording email sender and a fake Discord endpoint.
  - It covers:
    - graph validation errors
    - Edge-state propagation and trigger rules
    - retries, backoff timing and error classification
    - Deferral
    - Admission and concurrency caps
    - Cancellation, Replay, Re-run and idempotency keys
    - durable waits, Approvals, Loops and Sub-workflows
    - cron (including DST and catch-up), polling and Baseline polls
    - webhook HMAC and every intake response code
    - quotas and the space guard
    - retention
    - SSE resume
    - credential encryption, AAD and redaction (asserting that no secret appears in any API-visible text)
    - the Error workflow
    - fair scheduling with several Workspaces
  - **Hypothesis property tests** run through the same seam. They generate random DAGs with random scripted Step outcomes and assert:
    - every Step reaches a terminal status
    - the Run finalizes exactly once
    - no Step is both Skipped and executed
    - the Run's status matches the Unhandled-failure rule
  - **Tenancy tests** also live here:
    - A catalog test checks that every non-allowlisted table has `workspace_id NOT NULL`, RLS enabled and forced, a policy, and composite tenant foreign keys.
    - A cross-tenant test checks that every tenant table reads empty under another Workspace's setting.

- **Seam B: process-level faults.**
  - Real worker subprocesses run with failpoints enabled through `FAILPOINTS`: `after_claim`, `after_executor_before_commit`, `mid_completion_tx`, `before_heartbeat`, and others. Actions are crash, sleep, raise and drop_connection. Workers are killed with SIGKILL.
  - It proves:
    - lease recovery
    - fencing of late completions
    - exactly-once commit per Step
    - a merge enqueued exactly once
    - Runs always finalized
  - The main concurrency test runs 4 workers against 20 parallel branches merging into one Node, 200 times.
  - Assertions go through the API and the database.
  - The README and the design doc link each guarantee to its test.

- **Seam C: the expression corpus.** One golden file of `(expression, input, expected output or error)` runs through the Python `Expressions` interface and through the JS library in the frontend test runner. Any divergence fails CI.

- **Seam D: the browser smoke test.** One Playwright test against the composed app: start a guest Workspace, open a sample Workflow, start a Test Run, watch it finish live. No other UI tests until the editor is stable.

- **Load tests (M9, not run on each PR):**
  - queue throughput (Steps per second)
  - webhook intake rate
  - a noisy-tenant test showing that a quiet Workspace's queue lag stays bounded while another Workspace floods the queue
  - Results go into the design doc's measured-limits section.

- **CI:**
  - GitHub Actions runs seams A–D, plus the import-linter rules, the `now()` lint, pyright, ruff, Biome, and the generated-client freshness check.
  - `make test` runs the same suites locally after `docker compose up`.

- **Prior art:** none. The codebase is empty, so these seams set the pattern for every future test.

## Out of Scope

- **Self-hosting** in production, and any configuration that only self-hosting would need (ADR-0010).
- **Integrations:** OAuth app integrations, and a large integration catalogue.
- **User code:** user code execution of any kind, beyond the JSONata Expressions.
- **Nodes and plugins:** LLM and AI-agent Nodes; third-party Node plugins through entry points.
- **Workspace features:** the KV store; Workspace invites and multiple members in the UI; a usage-metering page; JSON import/export and Workflow templates; pinned data in Test Runs.
- **Triggers and approvals:** synchronous webhook responses; email approval links; Loop pagination over sources larger than 100 items.
- **Platform:** partitioning `run_events`; database backups; digest and batching; Git sync of Workflows; a custom domain.
- **Licensing:** an open-source license.

## Further Notes

- **Facts checked on 2026-12-06 that drive decisions:**
  - Railway's free plan: $5/month of usage, about 500 MB of RAM running continuously, a 0.5 GB volume, no SMTP, sleeps without outbound traffic, SSE cut at 5 min idle and 15 min maximum.
  - Brevo is the only free email provider that sends to any recipient without a domain you own.
  - Grafana Cloud Free: 10k metric series, 50 GB of traces and logs.
  - `jsonata-python` 0.7.2 supports `??` and `?:`, but its per-evaluation timeout fix is unreleased.
  - Re-check these at deploy time.
- **Re-checked at deploy time (2026-12-06):** Railway now gives a one-time 30-day trial with $5 of credit, then a Free plan with $1 of credit a month on which idle services sleep. The engine is never idle (a 1 s scheduler tick and a LISTEN connection), so it would not sleep and would exceed the credit. The demo moved to an Oracle Cloud Always Free VM (ADR-0011).
- **Spikes needed before relying on them:**
  - SKIP LOCKED inside a LATERAL subquery (M5)
  - the custom OTel IdGenerator (M2)
  - idle and loaded RSS on Railway (M0)
- **Design doc outline:**
  1. Problem and Airflow mapping
  2. Architecture
  3. Data model
  4. State machines
  5. Graph semantics
  6. Queue and leases
  7. Guarantees and where they stop (guarantee, mechanism, gap, test)
  8. Tenancy and security
  9. Measured limits
  10. Trade-offs, linking the ADRs
  11. What changes at 100× scale
- **Airflow mapping for the interview story:**
  - Workflow Version ≈ DAG
  - Run ≈ DAG run
  - Step ≈ task instance
  - Attempt ≈ try number
  - trigger rules ≈ trigger rules (but with a different default, ADR-0003)
  - Step outputs ≈ XCom
  - cron coalescing ≈ `catchup=False`
  - concurrency caps ≈ `max_active_runs`
