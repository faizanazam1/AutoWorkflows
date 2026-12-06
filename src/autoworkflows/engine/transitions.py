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
from typing import Any, Literal

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.graph import ERROR_PORT, Graph
from autoworkflows.domain.trigger_rules import (
    EdgeState,
    SourceOutcome,
    evaluate_trigger_rule,
    outgoing_edge_states,
)
from autoworkflows.engine.queue import ClaimedStep
from autoworkflows.infra.schema import APP_NOW, runs, step_attempts, step_runs, workflow_versions
from autoworkflows.nodes.sdk import Complete, Fail, NodeResult, Suspend
from autoworkflows.runs.events import (
    NewEvent,
    append_events,
    run_status_event,
    step_status_event,
)

CompletionResult = Literal["completed", "fenced"]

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
    conn: AsyncConnection, claimed: ClaimedStep, result: NodeResult
) -> CompletionResult:
    """Record the result of a claimed Step and advance the Run. Returns "fenced" if the lease
    no longer matches, in which case nothing else is changed."""
    if isinstance(result, Suspend):
        raise NotImplementedError("Suspend arrives with ticket 48")

    # 1. Every Step transition takes the Run row lock first (ADR-0002).
    run_row = (
        await conn.execute(
            select(runs.c.workflow_version_id).where(runs.c.id == claimed.run_id).with_for_update()
        )
    ).one()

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

    # 2. Fenced completion. The Step's own row is what the lease protects.
    values: dict[str, Any] = {
        "lease_id": None,
        "lease_expires_at": None,
        "finished_at": APP_NOW,
        "updated_at": APP_NOW,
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
        # A failure is handled when the Node has an `error` Edge (ADR-0003). Retries are not
        # here yet (ticket 23), so every Fail is final. The error object is also the output, so
        # downstream Nodes can read steps.<key>.output.message.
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
            outcome=outcome,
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
    if counters.pending_steps == 0:
        failed = counters.unhandled_failures > 0
        await conn.execute(
            update(runs)
            .where(runs.c.id == claimed.run_id, runs.c.status == "running")
            .values(
                status="failed" if failed else "succeeded",
                failure_reason="step_failed" if failed else None,
                finished_at=APP_NOW,
            )
        )
        events.append(
            run_status_event("failed", "step_failed") if failed else run_status_event("succeeded")
        )

    # 6. Timeline first (its NOTIFY carries the Run id), then wake idle workers.
    await append_events(conn, claimed.run_id, claimed.workspace_id, events)
    if any_queued:
        await conn.execute(text("SELECT pg_notify('step_ready', '')"))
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
