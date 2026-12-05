# AutoWorkflows

A workflow orchestration engine. Users define Workflows as graphs of Nodes, and the engine executes them as Runs made of durable, retried Steps.

## Definition

**Workspace**:
The tenant unit. Every Workflow, Run and Credential belongs to exactly one Workspace.
_Avoid_: Tenant, organization, account

**Workflow**:
A named, editable automation owned by a Workspace. It points at one active Workflow Version.
_Avoid_: Flow, pipeline, DAG

**Workflow Version**:
An immutable snapshot of a Workflow's graph. Every Run is pinned to exactly one.
_Avoid_: Revision, draft

**Node**:
One element of a Workflow Version's graph.
_Avoid_: Step, task, action

**Node type**:
The kind of a Node, such as HTTP, Transform, Condition, Loop or Delay.
_Avoid_: Step type, integration

**Trigger**:
The thing that starts Runs of a Workflow: a webhook, a schedule, a manual start, or polling.

## Execution

**Run**:
One execution of a Workflow Version.
_Avoid_: Execution, DAG run, job

**Child Run**:
A Run started by a Loop or Sub-workflow Step. It belongs to that parent Step.
_Avoid_: Sub-run, nested run

**Step**:
The execution of one Node within one Run. A Step is what the queue holds.
_Avoid_: Task instance, job, node run

**Attempt**:
One try at a Step. A Step has one or more Attempts. A retry is any Attempt after the first.
_Avoid_: Try, execution

**Suspended Step**:
A Step that is paused without holding a worker. A timer, an external event, or its Child Runs finishing resumes it.
_Avoid_: Sleeping, parked

**Skipped**:
The outcome of a Step that never ran because its branch was not taken.

**Upstream failed**:
The outcome of a Step that never ran because a Step it depends on had an Unhandled failure. It is different from Skipped.

**Unhandled failure**:
A failed Step whose failure was not routed anywhere by the graph. One Unhandled failure is enough to make its Run fail.

**Dead-letter queue**:
The Unhandled failures in failed Runs that have not been replayed yet. It is a view, not a separate status.
_Avoid_: Dead step, DLQ table
