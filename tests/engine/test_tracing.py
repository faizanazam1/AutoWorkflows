"""Tracing spike (ticket 18): one trace per Run, one span per Attempt, and a derived root span.

Runs go through the HTTP API and the in-process harness. Spans are read from an InMemorySpanExporter
behind a SimpleSpanProcessor, so each span is exported as soon as it ends.
"""

import uuid
from datetime import timedelta
from typing import Any

from httpx import AsyncClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from autoworkflows.engine.queue import LEASE_S
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import STRICT_POLICY
from autoworkflows.infra.tracing import new_tracer_provider, root_span_id_for_run
from autoworkflows.nodes.registry import NodeRegistry
from autoworkflows.nodes.sdk import Complete, NodeResult, StepContext
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.http_server import FakeResolver, ScriptedHttpServer, scripted_policy
from tests.harness.nodes import HookNode
from tests.harness.workflows import edge, graph, node, publish_workflow

RUNS = "/api/v1/runs"
WORKFLOWS = "/api/v1/workflows"


def _chain(failing: bool = False) -> dict[str, Any]:
    middle = node("b", outcome="fail", error_class="boom") if failing else node("b", output="B")
    return graph(
        [node("a", output="A"), middle, node("c", output="C")],
        [edge("e_ab", "a", "b"), edge("e_bc", "b", "c")],
    )


def _attempts(spans: list[ReadableSpan]) -> list[ReadableSpan]:
    return [span for span in spans if span.name.startswith("step ")]


def _trace_id(span: ReadableSpan) -> int:
    assert span.context is not None
    return span.context.trace_id


def _key(span: ReadableSpan) -> str:
    assert span.attributes is not None
    return str(span.attributes["node_key"])


def _root(spans: list[ReadableSpan]) -> ReadableSpan:
    roots = [span for span in spans if span.name == "run"]
    assert len(roots) == 1, [span.name for span in spans]
    return roots[0]


async def _run_to_completion(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    keyring: Keyring,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
    draft: dict[str, Any],
) -> tuple[uuid.UUID, list[ReadableSpan], AsyncClient]:
    exporter = InMemorySpanExporter()
    provider = new_tracer_provider(SimpleSpanProcessor(exporter))
    harness = EngineHarness(
        db,
        node_registry,
        expressions,
        scripted_policy(scripted_http, fake_dns),
        keyring,
        tracer_provider=provider,
    )
    try:
        ws = await workspace_factory.create()
        client = await as_workspace(ws.id, "editor")
        workflow_id = await publish_workflow(client, draft)
        response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
        assert response.status_code == 201, response.text
        run_id = uuid.UUID(response.json()["id"])
        await harness.run_until_idle()
    finally:
        await harness.aclose()
    return run_id, list(exporter.get_finished_spans()), client


async def test_three_step_run_is_one_trace_parented_to_the_derived_root(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    keyring: Keyring,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
) -> None:
    run_id, spans, _client = await _run_to_completion(
        workspace_factory,
        as_workspace,
        db,
        node_registry,
        expressions,
        keyring,
        scripted_http,
        fake_dns,
        _chain(),
    )

    root = _root(spans)
    attempts = _attempts(spans)
    assert len(spans) == 4
    assert sorted(_key(span) for span in attempts) == ["a", "b", "c"]

    # trace id = Run id, for every span.
    assert {_trace_id(span) for span in spans} == {run_id.int}

    # The root has no parent and the derived span id; each Attempt is a child of the root.
    assert root.parent is None
    assert root.context is not None
    assert root.context.span_id == root_span_id_for_run(run_id)
    for attempt in attempts:
        assert attempt.parent is not None
        assert attempt.parent.span_id == root_span_id_for_run(run_id)
        assert attempt.attributes is not None
        assert attempt.attributes["run_id"] == str(run_id)
        assert attempt.attributes["attempt"] == 1
        assert attempt.attributes["outcome"] == "succeeded"
    assert root.attributes is not None
    assert root.attributes["status"] == "succeeded"
    assert root.status.status_code != StatusCode.ERROR

    # Timestamps: the root spans every Attempt, and the Attempts run in chain order. The harness
    # database runs on a fake clock that does not move on its own (ADR-0008), so every instant
    # here is equal and the checks are non-strict. This test proves the explicit start and end
    # times are passed through; it does not exercise distinct instants.
    assert root.start_time is not None and root.end_time is not None
    for attempt in attempts:
        assert attempt.start_time is not None and attempt.end_time is not None
        assert root.start_time <= attempt.start_time <= attempt.end_time <= root.end_time
    by_key = {_key(span): span for span in attempts}
    assert by_key["a"].end_time is not None and by_key["b"].start_time is not None
    assert by_key["a"].end_time <= by_key["b"].start_time
    assert by_key["b"].end_time is not None and by_key["c"].start_time is not None
    assert by_key["b"].end_time <= by_key["c"].start_time


async def test_failed_run_root_and_failed_attempt_are_marked_as_errors(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    keyring: Keyring,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
) -> None:
    run_id, spans, client = await _run_to_completion(
        workspace_factory,
        as_workspace,
        db,
        node_registry,
        expressions,
        keyring,
        scripted_http,
        fake_dns,
        _chain(failing=True),
    )

    run = (await client.get(f"{RUNS}/{run_id}")).json()
    assert run["status"] == "failed"

    root = _root(spans)
    assert root.status.status_code == StatusCode.ERROR
    assert root.attributes is not None
    assert root.attributes["failure_reason"] == "step_failed"
    assert root.parent is None

    # "c" never ran (its upstream failed), so only "a" and "b" have Attempt spans.
    attempts = {_key(span): span for span in _attempts(spans)}
    assert set(attempts) == {"a", "b"}
    assert attempts["b"].attributes is not None
    assert attempts["b"].attributes["outcome"] == "failed"
    assert attempts["b"].attributes["error_class"] == "boom"
    assert attempts["b"].status.status_code == StatusCode.ERROR
    assert attempts["a"].status.status_code != StatusCode.ERROR
    assert {_trace_id(span) for span in spans} == {run_id.int}


async def test_an_attempt_whose_lease_lapsed_is_exported_as_a_lease_expired_span(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    keyring: Keyring,
) -> None:
    """The spike emits nothing for an Attempt that never completes (tracing-spike.md "Limits").
    Ticket 24 closes the lapsed Attempt during recovery, and the recovering worker exports it as
    a span with outcome lease_expired, before the recovered Attempt's own span."""
    exporter = InMemorySpanExporter()
    provider = new_tracer_provider(SimpleSpanProcessor(exporter))
    harness = EngineHarness(
        db,
        node_registry,
        expressions,
        STRICT_POLICY,
        keyring,
        tracer_provider=provider,
    )
    calls: list[int] = []
    recoverer = harness.new_worker("recoverer")

    async def hook(ctx: StepContext) -> NodeResult:
        calls.append(ctx.attempt)
        if len(calls) > 1:
            return Complete(output="recovered")
        db.advance_time(timedelta(seconds=LEASE_S + 1))
        await drain(recoverer)
        return Complete(output="late")

    try:
        ws = await workspace_factory.create()
        client = await as_workspace(ws.id, "editor")
        workflow_id = await publish_workflow(client, graph([node("a", HookNode.type)]))
        response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
        assert response.status_code == 201, response.text
        run_id = response.json()["id"]
        HookNode.hook = hook
        try:
            await harness.run_until_idle()
        finally:
            HookNode.hook = None
    finally:
        await harness.aclose()

    assert (await client.get(f"{RUNS}/{run_id}")).json()["status"] == "succeeded"
    spans = [span for span in _attempts(list(exporter.get_finished_spans())) if _key(span) == "a"]
    assert [
        (span.attributes["attempt"], span.attributes["outcome"])
        for span in spans
        if span.attributes
    ] == [
        (1, "lease_expired"),
        (2, "succeeded"),
    ]
