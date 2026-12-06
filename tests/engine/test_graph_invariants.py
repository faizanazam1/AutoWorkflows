"""Graph invariants over random DAGs (ticket 22, ADR-0003, engine-design "Propagation").

Hypothesis draws small acyclic graphs: random trigger rules, random scripted outcomes (succeed on
`main`, succeed on `alt`, or fail non-retryably) and random Edges on every port, including Error
Edges. Each example is a Workflow built through the API and run with `run_until_idle`, in its own
freshly cloned database, so examples cannot see each other.

Every outcome is checked against an oracle written in this file from the rules in
engine-design.md. The oracle does not import the domain code under test. Independent of the
oracle, the Run-level invariants are checked from the API alone.

The body is synchronous and drives each example with `asyncio.run`, because Hypothesis does not
run async test bodies. Each example takes only the session-scoped Postgres container, so the
function-scoped fixtures are not involved.
"""

import asyncio
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from httpx import AsyncClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from autoworkflows.api.app import create_app
from autoworkflows.infra.clock import FakeClock
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import SsrfPolicy
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings
from autoworkflows.nodes.condition import ConditionNode
from autoworkflows.nodes.http import HttpNode
from autoworkflows.nodes.registry import NodeRegistry
from autoworkflows.nodes.transform import TransformNode
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import (
    ServerAddress,
    TestDatabase,
    clone_database,
    drop_database,
    make_test_database,
)
from tests.harness.email import RecordingEmailSender
from tests.harness.engine import EngineHarness
from tests.harness.nodes import EchoNode, LoggerNode, ScriptedNode
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"

RULES = ("none_failed_min_one_success", "all_success", "all_done", "one_success")
# A Step's scripted outcome: succeed on main, succeed on alt, or fail (non-retryable).
OUTCOMES = ("main", "alt", "fail")
PORTS = ("main", "alt", "error")

STEP_TERMINAL = frozenset(("succeeded", "failed", "skipped", "upstream_failed", "cancelled"))
RUN_TERMINAL = frozenset(("succeeded", "failed", "cancelled"))


@dataclass(frozen=True)
class Edge:
    edge_id: str
    source: int
    target: int
    port: str


@dataclass(frozen=True)
class GraphSpec:
    """Nodes are numbered 0..n-1 and every Edge points from a lower to a higher number, so the
    graph is acyclic by construction."""

    rules: tuple[str, ...]
    outcomes: tuple[str, ...]
    edges: tuple[Edge, ...]

    @staticmethod
    def key(index: int) -> str:
        return f"n{index}"


@st.composite
def graph_specs(draw: st.DrawFn) -> GraphSpec:
    n = draw(st.integers(min_value=2, max_value=8))
    rules = tuple(draw(st.sampled_from(RULES)) for _ in range(n))
    outcomes = tuple(draw(st.sampled_from(OUTCOMES)) for _ in range(n))
    triples = [(s, t, p) for s in range(n) for t in range(s + 1, n) for p in PORTS]
    picked = draw(st.lists(st.sampled_from(triples), unique=True, max_size=20))
    edges = tuple(Edge(f"e{k}", s, t, p) for k, (s, t, p) in enumerate(picked))
    return GraphSpec(rules=rules, outcomes=outcomes, edges=edges)


# ---- oracle ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExpectedStep:
    status: str
    emitted_port: str | None
    handled: bool
    edge_states: dict[str, str]


@dataclass(frozen=True)
class ExpectedRun:
    status: str
    failure_reason: str | None


def _trigger(rule: str, states: list[str]) -> str:
    """The status of a Step whose incoming Edges are all decided: queued, skipped or
    upstream_failed. Written from engine-design.md, "Propagation"."""
    fired = states.count("fired")
    any_upstream_failed = "upstream_failed" in states
    if rule == "none_failed_min_one_success":
        if any_upstream_failed:
            return "upstream_failed"
        return "queued" if fired >= 1 else "skipped"
    if rule == "all_success":
        if fired == len(states):
            return "queued"
        return "upstream_failed" if any_upstream_failed else "skipped"
    if rule == "all_done":
        return "queued"
    assert rule == "one_success", rule
    if fired >= 1:
        return "queued"
    return "upstream_failed" if any_upstream_failed else "skipped"


def _outgoing_states(
    status: str, emitted: str | None, handled: bool, edges: list[Edge]
) -> dict[str, str]:
    """The state of each outgoing Edge of a Step that has finished. A handled failure emits
    `error` and so behaves like a success on that port. An unhandled failure, a skip and an
    upstream failure send their Edges to skipped, upstream_failed and upstream_failed."""
    if status == "skipped":
        return {e.edge_id: "skipped" for e in edges}
    if status == "upstream_failed" or (status == "failed" and not handled):
        return {e.edge_id: "upstream_failed" for e in edges}
    return {e.edge_id: ("fired" if e.port == emitted else "skipped") for e in edges}


def _oracle(spec: GraphSpec) -> tuple[dict[int, ExpectedStep], ExpectedRun]:
    n = len(spec.rules)
    outgoing = {i: [e for e in spec.edges if e.source == i] for i in range(n)}
    incoming = {i: [e for e in spec.edges if e.target == i] for i in range(n)}
    expected: dict[int, ExpectedStep] = {}
    out_states: dict[int, dict[str, str]] = {}

    # Edges only point upward, so every source is decided before its targets.
    for i in range(n):
        in_states = {e.edge_id: out_states[e.source][e.edge_id] for e in incoming[i]}
        outcome = spec.outcomes[i]
        # A root Step is queued at Run creation, whatever its trigger rule.
        reached = _trigger(spec.rules[i], list(in_states.values())) if incoming[i] else "queued"

        if reached != "queued":
            status, emitted, handled = reached, None, False
        elif outcome == "fail":
            handled = any(e.port == "error" for e in outgoing[i])
            status = "failed"
            emitted = "error" if handled else None
        else:
            status, emitted, handled = "succeeded", outcome, False

        expected[i] = ExpectedStep(status, emitted, handled, in_states)
        out_states[i] = _outgoing_states(status, emitted, handled, outgoing[i])

    unhandled = any(s.status == "failed" and not s.handled for s in expected.values())
    run = ExpectedRun("failed", "step_failed") if unhandled else ExpectedRun("succeeded", None)
    return expected, run


# ---- the example ----------------------------------------------------------------------------


def _draft(spec: GraphSpec) -> dict[str, Any]:
    nodes: list[dict[str, Any]] = []
    for i, outcome in enumerate(spec.outcomes):
        key = spec.key(i)
        if outcome == "fail":
            # Non-retryable, so the test does not depend on retry timing (ticket 23).
            config = node(key, outcome="fail", error_class="boom", retryable=False, output=key)
        else:
            config = node(key, outcome="succeed", port=outcome, output=key)
        nodes.append({**config, "trigger_rule": spec.rules[i]})
    edges = [
        edge(e.edge_id, spec.key(e.source), spec.key(e.target), port=e.port) for e in spec.edges
    ]
    return graph(nodes, edges)


def _registry() -> NodeRegistry:
    # The same Node types as the `node_registry` fixture in tests/conftest.py.
    registry = NodeRegistry()
    for node_type in (
        ScriptedNode,
        EchoNode,
        LoggerNode,
        TransformNode,
        HttpNode,
        ConditionNode,
    ):
        registry.register(node_type)
    return registry


async def _get(client: AsyncClient, path: str, **params: str) -> dict[str, Any]:
    response = await client.get(path, params=params or None)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _check_run(
    client: AsyncClient, run_id: str, spec: GraphSpec, expected: dict[int, ExpectedStep]
) -> None:
    expected_run = _oracle(spec)[1]
    steps_body = await _get(client, f"{RUNS}/{run_id}/steps")
    steps = {step["node_key"]: step for step in steps_body["items"]}
    run = await _get(client, f"{RUNS}/{run_id}")
    events_body = await _get(client, f"{RUNS}/{run_id}/events", limit="500")
    assert events_body.get("next_cursor") is None, "run has more events than one page"
    events: list[dict[str, Any]] = events_body["items"]

    assert set(steps) == {spec.key(i) for i in range(len(spec.rules))}

    for i in range(len(spec.rules)):
        key = spec.key(i)
        step = steps[key]
        exp = expected[i]
        # Every Step reaches a terminal status, and it is the one the oracle predicts.
        assert step["status"] in STEP_TERMINAL, f"{key} is {step['status']}"
        assert step["status"] == exp.status, f"{key}: expected {exp.status}, got {step}"
        # No Step is both skipped and executed.
        assert not (step["status"] == "skipped" and step["attempt"] > 0), key
        executed = exp.status in ("succeeded", "failed")
        assert step["attempt"] == (1 if executed else 0), f"{key} attempt {step['attempt']}"
        assert step["edge_states"] == exp.edge_states, f"{key} edge states"
        if exp.status == "succeeded" or (exp.status == "failed" and exp.handled):
            assert step["emitted_port"] == exp.emitted_port, key
        if exp.status == "failed":
            assert (step["handled"] is True) == exp.handled, key
        # Each Step gets exactly one terminal step_status event.
        terminal_events = [
            e
            for e in events
            if e["kind"] == "step_status"
            and e["node_key"] == key
            and e["data"]["status"] in STEP_TERMINAL
        ]
        assert len(terminal_events) == 1, f"{key} has {len(terminal_events)} terminal events"

    # The Run finalizes exactly once, with the status the oracle predicts.
    finalized = [
        e for e in events if e["kind"] == "run_status" and e["data"]["status"] in RUN_TERMINAL
    ]
    assert len(finalized) == 1, f"run finalized {len(finalized)} times"
    assert finalized[0]["data"]["status"] == expected_run.status
    assert finalized[0]["data"].get("failure_reason") == expected_run.failure_reason

    assert run["status"] == expected_run.status
    assert run["failure_reason"] == expected_run.failure_reason
    assert run["pending_steps"] == 0
    assert run["finished_at"] is not None

    # The Unhandled-failure rule, checked from the API alone.
    unhandled_from_api = any(
        s["status"] == "failed" and s["handled"] is not True for s in steps.values()
    )
    assert (run["status"] == "failed") == unhandled_from_api


async def _check_graph(server: ServerAddress, spec: GraphSpec) -> None:
    name = f"t_{uuid.uuid4().hex}"
    await clone_database(server, name)
    db: TestDatabase = make_test_database(server, name, FakeClock())
    expressions = Expressions()
    registry = _registry()
    settings_ = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=Path("/nonexistent/no-such-dist"),
    )
    app = create_app(
        settings_,
        db.api_engine,
        email_sender=RecordingEmailSender(),
        node_registry=registry,
    )
    as_workspace = AsWorkspace(app)
    harness = EngineHarness(db, registry, expressions, SsrfPolicy(), Keyring.parse(DEV_SECRET_KEYS))
    try:
        ws = await WorkspaceFactory(db).create()
        client = await as_workspace(ws.id, "editor")
        workflow_id = await publish_workflow(client, _draft(spec), name="Invariants")
        started = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
        assert started.status_code == 201, started.text
        run_id: str = started.json()["id"]

        await harness.run_until_idle()

        expected, _ = _oracle(spec)
        await _check_run(client, run_id, spec, expected)
    finally:
        await harness.aclose()
        await as_workspace.aclose()
        await db.dispose()
        expressions.close()
        await drop_database(server, name)


@given(spec=graph_specs())
@settings(
    max_examples=25,
    deadline=None,
    derandomize=True,
    suppress_health_check=[HealthCheck.too_slow],
)
def test_random_graphs_hold_the_engine_invariants(
    postgres_server: ServerAddress, spec: GraphSpec
) -> None:
    asyncio.run(_check_graph(postgres_server, spec))
