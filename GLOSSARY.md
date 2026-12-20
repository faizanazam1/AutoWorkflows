# AutoWorkflows

A workflow orchestration engine. Users define Workflows as graphs of Nodes, and the engine executes them as Runs made of durable, retried Steps.

## Definition

**Workspace**:
The tenant unit. Every Workflow, Run and Credential belongs to exactly one Workspace. Run locally, the app has no accounts, so exactly one Workspace exists and the UI never shows it. On the hosted preview with Cloudflare Access, each signed-in email has its own Workspace, created on that person's first request.
_Avoid_: Tenant, organization, account

**Workflow**:
A named, editable automation owned by a Workspace. It points at one active Workflow Version.
_Avoid_: Flow, pipeline, DAG

**Workflow Version**:
An immutable snapshot of a Workflow's graph. Every Run is pinned to exactly one.
_Avoid_: Revision, draft

**Draft**:
The mutable, unpublished graph of a Workflow that the editor saves to. Runs never execute a Draft directly.
_Avoid_: Working copy, unsaved version

**Publish**:
Turning the Draft into a new Workflow Version and making it the one Triggers fire.
_Avoid_: Deploy, activate, save

**Test Run**:
A Run started from the editor against a snapshot of the Draft. The snapshot is a hidden Workflow Version.
_Avoid_: Dry run, preview run

**Starter workflow**:
A ready-made example Workflow offered when creating a new one. Choosing one makes an ordinary, unpublished Workflow from it.
_Avoid_: Template (that word means a `{{ Expression }}` config value), sample, demo

**Body Workflow**:
An ordinary Workflow that a Loop or Sub-workflow Node runs as Child Runs. The version it runs is pinned when the parent is published.
_Avoid_: Inner workflow, child workflow

**Workflow output**:
An optional Expression on a Workflow, evaluated over its own Steps when a Run succeeds. It is the value a Body Workflow returns to its parent.
_Avoid_: Return value, result node

**Error workflow**:
The Workflow a Workspace names to run whenever one of its Root Runs fails.
_Avoid_: Failure handler, catch workflow

**Node**:
One element of a Workflow Version's graph.
_Avoid_: Step, task, action

**Node key**:
A Node's stable, unique identifier within its graph. Templates use it to refer to the Node's output. It is different from the Node's display name.
_Avoid_: Node id, node name (in templates)

**Root Node**:
A Node with no incoming Edges. Every Root Node receives the trigger payload.
_Avoid_: Start node, entry node

**Node type**:
The kind of a Node, such as HTTP, Transform, Condition, Loop or Delay.
_Avoid_: Step type, integration

**Expression**:
A JSONata expression evaluated against a Run's data (`trigger`, `steps.<key>.output`).
_Avoid_: Formula, script, code

**Template**:
A Node config value containing `{{ Expression }}` placeholders. When the whole value is one placeholder it keeps the Expression's type; otherwise the result is text.
_Avoid_: Mapping, binding

**Trigger**:
The thing that starts Runs of a Workflow: a webhook, a schedule, a manual start, or polling.

**Baseline poll**:
The first poll of a polling Trigger after it is enabled. It records every existing item as seen and starts no Runs.

**Edge**:
A directed connection from one Node's Output port to another Node.
_Avoid_: Link, connection, wire

**Output port**:
A named exit of a Node that Edges leave from. Every Node has `main` (a Condition has `true`/`false` instead) and may also have `error`.
_Avoid_: Handle, output, branch

**Error edge**:
An Edge leaving a Node's `error` port. It is the only way a graph handles a failure.
_Avoid_: Fallback path, continue on error

**Trigger rule**:
The condition over a Node's incoming Edge states that decides whether its Step runs, is Skipped, or is Upstream failed. The default is `none_failed_min_one_success`.
_Avoid_: Join mode, merge rule

## Execution

**Run**:
One execution of a Workflow Version.
_Avoid_: Execution, DAG run, job

**Child Run**:
A Run started by a Loop or Sub-workflow Step. It belongs to that parent Step.
_Avoid_: Sub-run, nested run

**Root Run**:
A Run that is not a Child Run. Only Root Runs fire the Workspace's error workflow.

**Admission**:
The moment a queued Run is allowed to start, within its Workflow's concurrency cap. Its Steps exist only from Admission onward.

**Step**:
The execution of one Node within one Run. A Step is what the queue holds.
_Avoid_: Task instance, job, node run

**Attempt**:
One try at a Step. A Step has one or more Attempts. A retry is any Attempt after the first.
_Avoid_: Try, execution

**Job**:
A unit of system work that is not a Step, such as cancelling a Child Run, polling a Trigger, or pruning old data.
_Avoid_: Task, background task (for Steps)

**Deferral**:
Putting a claimed Step back in the queue because an outbound rate limit is exhausted. It is not an Attempt and uses no retry budget.
_Avoid_: Throttle retry, backoff

**Suspended Step**:
A Step that is paused without holding a worker. A timer, an external event, or its Child Runs finishing resumes it.
_Avoid_: Sleeping, parked

**Resume token**:
A one-time secret that resumes one waiting Step, either through its resume URL or as an Approval decision.

**Approval**:
A Step suspended until the user approves or rejects it.

**Run event**:
One append-only entry in a Run's timeline: a status change of the Run or a Step, or a log line. Live updates are a stream of Run events.
_Avoid_: Step log, activity

**Skipped**:
The outcome of a Step that never ran because its branch was not taken.

**Upstream failed**:
The outcome of a Step that never ran because a Step it depends on had an Unhandled failure. It is different from Skipped.

**Edge state**:
What happened on one Edge in one Run: `fired`, `skipped` or `upstream_failed`.

**Unhandled failure**:
A failed Step whose Node has no Error edge. One Unhandled failure is enough to make its Run fail.
_Avoid_: Dead step

**Handled failure**:
A failed Step whose failure was routed through an Error edge. It does not fail the Run.

## Integrations

**Credential**:
A stored, encrypted secret of one kind, such as an API key, a bot token, a webhook URL or a service account key file. A Node or a Trigger names the Credential it uses.
_Avoid_: Connection, login, account

**Display value**:
The one non-secret detail of a Credential that the Credentials list shows under its name, such as a service account's email address. It is stored in plaintext, so it is never a secret.
_Avoid_: Preview, hint

**Polling source**:
Where a polling Trigger reads its items from: an HTTP request (`http`) or an IMAP mailbox (`imap`).
_Avoid_: Feed, poller

**Provider adapter**:
The pure code for one AI provider. It builds that provider's request and reads its answer, and it does no I/O (`domain/ai_providers.py`).
_Avoid_: SDK, client, driver

## Recovery

**Cancellation**:
Ending a Run on request. It is final in the database immediately, and a side effect already in flight may still happen.

**Replay**:
A new Run of the same Workflow Version that reuses the outputs of every Step upstream of the replay point and executes the rest again.
_Avoid_: Retry (that is a new Attempt of a Step), resume

**Re-run**:
A fresh Run on the Workflow's current active version, with the original trigger payload. It reuses nothing.

**Lineage**:
A Run together with all its Replays. Steps in one Lineage share idempotency keys.

**Dead-letter queue**:
The Unhandled failures in failed Runs that have not been replayed yet. It is a view, not a separate status.
_Avoid_: Dead step, DLQ table
