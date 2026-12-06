"""Step completion, edge propagation and Run finalization (engine-design.md "Completion
transaction" and "Propagation"; ADR-0002, ADR-0003).

complete_step runs in one transaction on the caller's connection:
  1. lock the Run row (every Step transition takes it first)
  2. fenced UPDATE of the Step on lease_id and status='running'; zero rows means fenced out
  3. close the Attempt row
  4. propagate Edge states through the version graph, in the same transaction
  5. decrement runs.pending_steps by the Steps that became terminal; at 0, finalize the Run
  6. append the Run events of steps 2, 4 and 5, in order, in this transaction (runs/events.py)
  7. NOTIFY step_ready if any Step became queued
"""

import uuid
from collections import defaultdict, deque
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Literal

from sqlalchemy import Float, Integer, cast, func, literal_column, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.expression_data import build_expression_data
from autoworkflows.domain.graph import ERROR_PORT, Graph
from autoworkflows.domain.retries import retry_after_within_limit
from autoworkflows.domain.trigger_rules import (
    EdgeState,
    SourceOutcome,
    evaluate_trigger_rule,
    outgoing_edge_states,
)
from autoworkflows.engine.queue import ClaimedStep, failed_attempts
from autoworkflows.engine.waits import WaitToken
from autoworkflows.infra.expressions import UNDEFINED, ExpressionError, Expressions
from autoworkflows.infra.failpoints import failpoint
from autoworkflows.infra.schema import APP_NOW, runs, step_attempts, step_runs, workflow_versions
from autoworkflows.infra.workspace_slots import release_running_slots
from autoworkflows.nodes.sdk import Complete, Fail, NodeResult, RetryPolicy, Suspend
from autoworkflows.runs.admission import admit_queued, lock_workflow
from autoworkflows.runs.approvals import APPROVAL_TIMEOUT, open_approval, time_out_approval
from autoworkflows.runs.children import spawn_child_runs, wake_parent
from autoworkflows.runs.creation import ConcurrencyLimitReached, RunCreationError, StorageFull
from autoworkflows.runs.error_workflow import ErrorWorkflowContext, fire_error_workflow
from autoworkflows.runs.events import (
    NewEvent,
    append_events,
    run_status_event,
    step_status_event,
)
from autoworkflows.runs.quotas import QuotaExceeded

# "completed": the Step's result is recorded and the Run is still going. "finalized": the same
# transaction also finalized the Run (the trace root is emitted for that one). "fenced": nothing
# changed.
CompletionResult = Literal["completed", "finalized", "fenced"]

# An outgoing Edge as the propagation needs it: (edge_id, port, target node key).
_OutEdge = tuple[str, str, str]

_EDGE_STATE_SQL = text(
    """
    UPDATE step_runs
    SET edge_states = edge_states || jsonb_build_object(
          CAST(:edge_id AS text), CAST(:state AS text)),
        pending_deps = pending_deps - 1,
        updated_at = app_now()
    WHERE run_id = :run_id AND node_key = :node_key
    RETURNING pending_deps, edge_states
    """
).columns(step_runs.c.pending_deps, step_runs.c.edge_states)


async def complete_step(
    conn: AsyncConnection,
    claimed: ClaimedStep,
    result: NodeResult,
    retry: RetryPolicy,
    *,
    error_workflow: ErrorWorkflowContext,
    expressions: Expressions,
    wait_token: WaitToken | None = None,
) -> CompletionResult:
    """Record the result of a claimed Step and advance the Run. Returns "fenced" if the lease
    no longer matches, in which case nothing else is changed. A retryable failure with Attempts
    left is re-queued instead (see _schedule_retry); `retry` is the Step's effective policy.
    `error_workflow` is what a failed Root Run needs to start the Workspace's error workflow."""
    # 1. Every Step transition takes the Run row lock first (ADR-0002).
    run_row = (
        await conn.execute(
            select(runs.c.workflow_id, runs.c.workflow_version_id)
            .where(runs.c.id == claimed.run_id)
            .with_for_update()
        )
    ).one()

    if isinstance(result, Suspend) and result.spawn_children is not None:
        # Child Runs (ticket 51): the Step waits for them. A refusal to create one fails the Step,
        # and the failure goes on below like any other (its Error edge, or unhandled).
        waited = await _wait_for_children(conn, claimed, result, error_workflow)
        if isinstance(waited, str):
            return waited
        result = waited
    elif isinstance(result, Suspend):
        return await _suspend(conn, claimed, result, wait_token, run_row.workflow_id)

    # The version graph is immutable, so it can be read before the Step is completed.
    graph_json = (
        await conn.execute(
            select(workflow_versions.c.graph).where(
                workflow_versions.c.id == run_row.workflow_version_id
            )
        )
    ).scalar_one()
    graph = Graph.model_validate(graph_json)
    out_edges: dict[str, list[_OutEdge]] = defaultdict(list)
    for edge in graph.edges:
        out_edges[edge.from_].append((edge.id, edge.port, edge.to))
    rules: dict[str, str] = {node.key: node.trigger_rule for node in graph.nodes}

    # A retryable failure with Attempts left is not final: it goes back to the queue, and
    # nothing downstream moves (pending_steps and the Edge states are unchanged).
    if isinstance(result, Fail):
        result = _apply_rate_limit(result)
        # This Attempt is not yet counted (its outcome is still open), so the failures so far
        # plus this one are the budget it spends.
        failures = await failed_attempts(conn, claimed.id) + 1
        if result.retryable and failures < retry.max_attempts:
            return await _schedule_retry(conn, claimed, result, retry, failures)

    # 2. Fenced completion. The Step's own row is what the lease protects. A terminal result
    # ends the resumed phase, so the resume and the suspend state are cleared.
    values: dict[str, Any] = {
        "lease_id": None,
        "lease_expires_at": None,
        "finished_at": APP_NOW,
        "updated_at": APP_NOW,
        "resume": None,
        "state": None,
        # A Wait's sealed resume URL is only for expression data while the Step waits.
        "resume_url_key_version": None,
        "resume_url_nonce": None,
        "resume_url_ciphertext": None,
    }
    error_class: str | None = None
    message: str | None = None
    handled = False
    if isinstance(result, Complete):
        outcome: SourceOutcome = "succeeded"
        emitted_port: str | None = result.port
        values.update(
            status="succeeded",
            output=result.output,
            emitted_port=result.port,
            error=None,
            handled=None,
        )
    else:
        assert isinstance(result, Fail)
        outcome = "failed"
        # Reached only when the failure is final: not retryable, or out of Attempts. A failure
        # is handled when the Node has an `error` Edge (ADR-0003). The error object is also the
        # output, so downstream Nodes can read steps.<key>.output.message.
        handled = any(port == ERROR_PORT for _, port, _ in out_edges[claimed.node_key])
        emitted_port = ERROR_PORT if handled else None
        error_obj: dict[str, Any] = {
            "error_class": result.error_class,
            "message": result.message,
            "attempt": claimed.attempt,
        }
        values.update(
            status="failed",
            output=error_obj if handled else None,
            emitted_port=emitted_port,
            handled=handled,
            error=error_obj,
        )
        error_class, message = result.error_class, result.message

    fenced = (
        await conn.execute(
            update(step_runs)
            .where(
                step_runs.c.id == claimed.id,
                step_runs.c.lease_id == claimed.lease_id,
                step_runs.c.status == "running",
            )
            .values(**values)
            .returning(step_runs.c.node_key)
        )
    ).first()
    if fenced is None:
        return "fenced"
    if isinstance(result, Fail) and result.error_class == APPROVAL_TIMEOUT:
        # The timer ended the approval: it is closed as timed_out (ticket 50).
        await time_out_approval(conn, step_id=claimed.id)
    # The timeline for this transaction, in the order the changes happen.
    events: list[NewEvent] = [
        step_status_event(
            step_id=claimed.id,
            node_key=claimed.node_key,
            status=outcome,
            attempt=claimed.attempt,
            error_class=error_class,
            handled=True if handled else None,
        )
    ]

    # 3. Close the Attempt that this lease was executing.
    await conn.execute(
        update(step_attempts)
        .where(
            step_attempts.c.step_id == claimed.id,
            step_attempts.c.attempt_no == claimed.attempt,
        )
        .values(
            finished_at=APP_NOW,
            outcome=_attempt_outcome(outcome, error_class),
            error_class=error_class,
            message=message,
        )
    )

    # 4. Propagate, in this transaction, along the Edges of the Run's own version graph.
    source_edges = [(edge_id, port) for edge_id, port, _ in out_edges[claimed.node_key]]
    source_states = outgoing_edge_states(
        outcome, source_edges, emitted_port=emitted_port, handled=handled
    )
    terminal_extra, any_queued, propagated = await _propagate(
        conn,
        run_id=claimed.run_id,
        finished_key=claimed.node_key,
        finished_states=source_states,
        out_edges=out_edges,
        rules=rules,
    )
    events.extend(propagated)

    # 5. pending_steps counts the completed Step and every Step that became terminal above.
    unhandled = 1 if outcome == "failed" and not handled else 0
    counters = (
        await conn.execute(
            update(runs)
            .where(runs.c.id == claimed.run_id, runs.c.status == "running")
            .values(
                pending_steps=runs.c.pending_steps - (1 + terminal_extra),
                unhandled_failures=runs.c.unhandled_failures + unhandled,
            )
            .returning(runs.c.pending_steps, runs.c.unhandled_failures)
        )
    ).one()
    finalized = counters.pending_steps == 0
    run_failed = False
    if finalized:
        failed = counters.unhandled_failures > 0
        reason: str | None = "step_failed" if failed else None
        run_output: Any = None
        if not failed:
            # The Workflow's output Expression (ticket 51) becomes the Run's output. A failing
            # Expression fails the Run, so the error workflow hears about it too.
            run_output, output_error = await _run_output(
                conn, expressions, run_row.workflow_version_id, claimed.run_id
            )
            if output_error is not None:
                failed, reason = True, "output_failed"
        run_failed = failed
        await conn.execute(
            update(runs)
            .where(runs.c.id == claimed.run_id, runs.c.status == "running")
            .values(
                status="failed" if failed else "succeeded",
                failure_reason=reason,
                output=None if failed else run_output,
                finished_at=APP_NOW,
            )
        )
        events.append(
            run_status_event("failed", reason) if failed else run_status_event("succeeded")
        )

    # A finished Child Run wakes its parent Step (child -> parent, ticket 51). It runs before the
    # Workflow admission below, so the lock order is child Run -> parent Run -> Workflow.
    woke_parent = finalized and await wake_parent(conn, child_run_id=claimed.run_id)

    failpoint("mid_completion_tx")
    # 6. Timeline first (its NOTIFY carries the Run id), then wake idle workers.
    await append_events(conn, claimed.run_id, claimed.workspace_id, events)
    # 7. Admission (ticket 30). A finished Run frees a slot of its Workflow: lock the Workflow
    # row (Run → Workflow), then admit the oldest queued Runs that fit. Admission admits the
    # queued Runs' own Steps and notifies for them.
    if finalized:
        workflow = await lock_workflow(conn, run_row.workflow_id)
        if workflow is not None:
            await admit_queued(
                conn,
                workspace_id=claimed.workspace_id,
                workflow_id=run_row.workflow_id,
                max_concurrent_runs=workflow.max_concurrent_runs,
                run_timeout_s=workflow.run_timeout_s,
            )
    # 8. Error workflow (ticket 29): a failed Root Run starts one Run of the Workspace's error
    # workflow, in this transaction. A refusal is logged on this Run and does not undo the finalize.
    if run_failed:
        refusal = await fire_error_workflow(
            conn,
            workspace_id=claimed.workspace_id,
            run_id=claimed.run_id,
            context=error_workflow,
        )
        if refusal is not None:
            await append_events(conn, claimed.run_id, claimed.workspace_id, [refusal])
    # 9. The Step left `running`: give its Workspace slot back. Last, so no lock is taken after it
    # (engine-design.md "Fair scheduling").
    await release_running_slots(conn, claimed.workspace_id)
    if any_queued or woke_parent:
        await conn.execute(text("SELECT pg_notify('step_ready', '')"))
    return "finalized" if finalized else "completed"


def _attempt_outcome(outcome: str, error_class: str | None) -> str:
    """The outcome an Attempt closes with. A timed-out Attempt is `timeout` and a lapsed lease
    is `lease_expired` (spec: an expired lease counts as an Attempt); otherwise the Attempt
    keeps the outcome its completion gave it."""
    if error_class in ("timeout", "lease_expired"):
        return error_class
    return outcome


def _apply_rate_limit(result: Fail) -> Fail:
    """A retryable failure whose Retry-After is over the 15-minute limit fails now, as
    rate_limited_too_long, rather than waiting that long (spec "Retries and error
    classification")."""
    if (
        not result.retryable
        or result.retry_after_s is None
        or retry_after_within_limit(result.retry_after_s)
    ):
        return result
    return replace(
        result,
        error_class="rate_limited_too_long",
        message=(
            f"{result.message}; Retry-After of {result.retry_after_s:g} s is over the 15 minute "
            "limit"
        ),
        retryable=False,
        retry_after_s=None,
    )


async def _wait_for_children(
    conn: AsyncConnection,
    claimed: ClaimedStep,
    result: Suspend,
    error_workflow: ErrorWorkflowContext,
) -> CompletionResult | Fail:
    """The Step waits for its Child Runs (ticket 51). Returns the completion result ("completed",
    or "fenced" when the lease is gone), or the Fail the Step takes when a child could not be
    created. A refused creation rolls back the whole savepoint, so nothing is half written.

    The Step's row is updated first, fenced on the lease, which holds its row lock for the rest
    of the savepoint. The Run lock was taken by complete_step. Children are created on the
    parent's pinned Body version (runs/children.py)."""
    try:
        async with conn.begin_nested():
            fenced = (
                await conn.execute(
                    update(step_runs)
                    .where(
                        step_runs.c.id == claimed.id,
                        step_runs.c.lease_id == claimed.lease_id,
                        step_runs.c.status == "running",
                    )
                    .values(
                        status="waiting",
                        lease_id=None,
                        lease_expires_at=None,
                        available_at=None,
                        state=result.state,
                        resume=None,
                        updated_at=APP_NOW,
                    )
                    .returning(step_runs.c.node_key)
                )
            ).first()
            if fenced is None:
                return "fenced"
            await spawn_child_runs(
                conn,
                parent_run_id=claimed.run_id,
                parent_step_id=claimed.id,
                node_key=claimed.node_key,
                children=result.spawn_children,
                catalog=error_workflow.catalog,
                quotas=error_workflow.quotas,
                space=error_workflow.space,
            )
    except (RunCreationError, QuotaExceeded, StorageFull, ConcurrencyLimitReached) as exc:
        message = exc.title() if isinstance(exc, QuotaExceeded) else exc.message
        return Fail("child_refused", f"a Child Run could not be started: {message}")

    await conn.execute(
        update(step_attempts)
        .where(
            step_attempts.c.step_id == claimed.id,
            step_attempts.c.attempt_no == claimed.attempt,
        )
        .values(finished_at=APP_NOW, outcome="suspended")
    )
    await append_events(
        conn,
        claimed.run_id,
        claimed.workspace_id,
        [
            step_status_event(
                step_id=claimed.id,
                node_key=claimed.node_key,
                status="waiting",
                attempt=claimed.attempt,
            )
        ],
    )
    await release_running_slots(conn, claimed.workspace_id)
    return "completed"


async def _run_output(
    conn: AsyncConnection,
    expressions: Expressions,
    version_id: uuid.UUID,
    run_id: uuid.UUID,
) -> tuple[Any, str | None]:
    """The Run's output: the Workflow's output Expression over {trigger, steps}, evaluated on the
    Steps as they are now. Returns (output, None), or (None, error code) when it does not evaluate.
    A Version without an output Expression gives (None, None)."""
    expression = (
        await conn.execute(
            select(workflow_versions.c.output_expression).where(
                workflow_versions.c.id == version_id
            )
        )
    ).scalar_one()
    if expression is None:
        return None, None
    run = (
        await conn.execute(select(runs.c.trigger_payload).where(runs.c.id == run_id))
    ).scalar_one()
    rows = (
        await conn.execute(
            select(
                step_runs.c.node_key,
                step_runs.c.status,
                step_runs.c.output,
                step_runs.c.handled,
            ).where(step_runs.c.run_id == run_id)
        )
    ).all()
    outputs = {
        key: output
        for key, status, output, handled in rows
        if status == "succeeded" or (status == "failed" and handled)
    }
    data = build_expression_data(run, outputs, [row.node_key for row in rows])
    try:
        value = await expressions.evaluate(expression, data)
    except ExpressionError as exc:
        return None, exc.code
    return (None if value is UNDEFINED else value), None


def _wake_time(wake_at_s: float | None) -> Any:
    """The database time a waiting Step is due: app_now() plus the seconds, or NULL for none."""
    if wake_at_s is None:
        return None
    interval: Any = func.make_interval(0, 0, 0, 0, 0, 0, cast(wake_at_s, Float))
    return literal_column("app_now()") + interval


async def _suspend(
    conn: AsyncConnection,
    claimed: ClaimedStep,
    result: Suspend,
    wait_token: WaitToken | None,
    workflow_id: uuid.UUID,
) -> CompletionResult:
    """The Step waits (ticket 48). It goes to `waiting`, due `wake_at_s` seconds of the database
    clock from now, with its lease cleared and `state` stored. The Attempt closes as `suspended`.

    Nothing else moves: pending_steps and the Edge states are unchanged, so the Run stays running
    and no downstream Step is touched. The Run lock was taken by complete_step, and the update is
    fenced on the lease. The runtime has already rejected a Suspend with no wake time."""
    if result.wake_at_s is None and wait_token is None and result.approval is None:
        raise ValueError("a Suspend reaches the completion with no wake time, token or approval")
    # With no wake time (a Wait without a timeout) available_at stays NULL: the claim and the
    # next-due query only pick up a waiting Step whose available_at has passed, so it waits for
    # its resume.
    wake_at = _wake_time(result.wake_at_s)
    token_values: dict[str, Any] = {}
    if wait_token is not None:
        token_values = {
            "resume_token_hash": wait_token.token_hash,
            "resume_token_used_at": None,
            "resume_url_key_version": wait_token.sealed.key_version,
            "resume_url_nonce": wait_token.sealed.nonce,
            "resume_url_ciphertext": wait_token.sealed.ciphertext,
        }
    fenced = (
        await conn.execute(
            update(step_runs)
            .where(
                step_runs.c.id == claimed.id,
                step_runs.c.lease_id == claimed.lease_id,
                step_runs.c.status == "running",
            )
            .values(
                status="waiting",
                lease_id=None,
                lease_expires_at=None,
                available_at=wake_at,
                state=result.state,
                resume=None,
                updated_at=APP_NOW,
                **token_values,
            )
            .returning(step_runs.c.node_key)
        )
    ).first()
    if fenced is None:
        return "fenced"
    await conn.execute(
        update(step_attempts)
        .where(
            step_attempts.c.step_id == claimed.id,
            step_attempts.c.attempt_no == claimed.attempt,
        )
        .values(finished_at=APP_NOW, outcome="suspended")
    )
    if result.approval is not None:
        # The pending approval a person decides through the API (ticket 50).
        await open_approval(
            conn,
            workspace_id=claimed.workspace_id,
            run_id=claimed.run_id,
            step_id=claimed.id,
            node_key=claimed.node_key,
            workflow_id=workflow_id,
            message=result.approval.message,
        )
    await append_events(
        conn,
        claimed.run_id,
        claimed.workspace_id,
        [
            step_status_event(
                step_id=claimed.id,
                node_key=claimed.node_key,
                status="waiting",
                attempt=claimed.attempt,
            )
        ],
    )
    await release_running_slots(conn, claimed.workspace_id)
    return "completed"


async def _schedule_retry(
    conn: AsyncConnection,
    claimed: ClaimedStep,
    result: Fail,
    retry: RetryPolicy,
    failures: int,
) -> CompletionResult:
    """Put the Step back in the queue, due later. The delay is the larger of Retry-After and a
    full-jitter backoff, random() * min(max_delay, base * 2^(failures-1)), computed in SQL from
    app_now() (ADR-0008). `failures` counts the Attempts that spend budget, this one included.
    The Step stays non-terminal, so pending_steps is unchanged.

    The Run lock was taken by complete_step, and the update is fenced on the lease."""
    cap = func.least(
        cast(retry.max_delay_s, Float),
        cast(retry.base_delay_s, Float) * func.power(2.0, cast(failures - 1, Integer)),
    )
    delay = func.greatest(cast(result.retry_after_s or 0.0, Float), func.random() * cap)
    fenced = (
        await conn.execute(
            update(step_runs)
            .where(
                step_runs.c.id == claimed.id,
                step_runs.c.lease_id == claimed.lease_id,
                step_runs.c.status == "running",
            )
            .values(
                status="queued",
                lease_id=None,
                lease_expires_at=None,
                available_at=literal_column("app_now()")
                + func.make_interval(0, 0, 0, 0, 0, 0, delay),
                error={
                    "error_class": result.error_class,
                    "message": result.message,
                    "attempt": claimed.attempt,
                },
                updated_at=APP_NOW,
            )
            .returning(step_runs.c.node_key)
        )
    ).first()
    if fenced is None:
        return "fenced"
    await conn.execute(
        update(step_attempts)
        .where(
            step_attempts.c.step_id == claimed.id,
            step_attempts.c.attempt_no == claimed.attempt,
        )
        .values(
            finished_at=APP_NOW,
            outcome=_attempt_outcome("retry_scheduled", result.error_class),
            error_class=result.error_class,
            message=result.message,
        )
    )
    await append_events(
        conn,
        claimed.run_id,
        claimed.workspace_id,
        [
            step_status_event(
                step_id=claimed.id,
                node_key=claimed.node_key,
                status="queued",
                attempt=claimed.attempt,
                error_class=result.error_class,
            )
        ],
    )
    await release_running_slots(conn, claimed.workspace_id)
    return "completed"


async def _propagate(
    conn: AsyncConnection,
    *,
    run_id: uuid.UUID,
    finished_key: str,
    finished_states: dict[str, EdgeState],
    out_edges: Mapping[str, list[_OutEdge]],
    rules: Mapping[str, str],
) -> tuple[int, bool, list[NewEvent]]:
    """Apply the Edge states of a finished Step, then spread Skipped and Upstream-failed Steps.

    Returns (number of Steps that became terminal here, whether any Step became queued, and the
    step_status events of every Step whose status changed here, in order).
    """
    terminal = 0
    any_queued = False
    events: list[NewEvent] = []
    work: deque[tuple[str, dict[str, EdgeState]]] = deque([(finished_key, finished_states)])
    while work:
        source_key, states = work.popleft()
        for edge_id, _port, target in out_edges[source_key]:
            state = states[edge_id]
            row = (
                await conn.execute(
                    _EDGE_STATE_SQL,
                    {"edge_id": edge_id, "state": state, "run_id": run_id, "node_key": target},
                )
            ).one()
            if row.pending_deps > 0:
                continue
            target_status = evaluate_trigger_rule(rules[target], row.edge_states)
            target_edges = [(eid, port) for eid, port, _ in out_edges[target]]
            if target_status == "queued":
                target_id = (
                    await conn.execute(
                        update(step_runs)
                        .where(step_runs.c.run_id == run_id, step_runs.c.node_key == target)
                        .values(status="queued", available_at=APP_NOW, updated_at=APP_NOW)
                        .returning(step_runs.c.id)
                    )
                ).scalar_one()
                events.append(
                    step_status_event(step_id=target_id, node_key=target, status="queued")
                )
                any_queued = True
                continue
            target_id = (
                await conn.execute(
                    update(step_runs)
                    .where(step_runs.c.run_id == run_id, step_runs.c.node_key == target)
                    .values(status=target_status, finished_at=APP_NOW, updated_at=APP_NOW)
                    .returning(step_runs.c.id)
                )
            ).scalar_one()
            events.append(
                step_status_event(step_id=target_id, node_key=target, status=target_status)
            )
            terminal += 1
            work.append((target, outgoing_edge_states(target_status, target_edges)))
    return terminal, any_queued, events
