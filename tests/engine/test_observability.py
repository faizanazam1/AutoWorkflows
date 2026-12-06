"""Observability (ticket 56): engine metrics, the OTEL_* exporter rule, and JSON log fields.

Metrics are read from an in-memory reader that infra.metrics.install points the engine at. The
tests run without any tracer, so they also show that metrics do not depend on tracing.
"""

import json
import logging
import uuid
from datetime import timedelta
from typing import Any

import pytest
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader

from autoworkflows.engine.queue import LEASE_S
from autoworkflows.infra import metrics
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import STRICT_POLICY
from autoworkflows.infra.logging_setup import (
    JsonFormatter,
    install_log_context,
    set_attempt,
    step_context,
    trace_id_hex,
)
from autoworkflows.infra.telemetry import build_telemetry, metrics_enabled, traces_enabled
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
MetricPoint = tuple[dict[str, Any], float]


@pytest.fixture
def metric_reader() -> Any:
    reader = InMemoryMetricReader()
    metrics.install(MeterProvider(metric_readers=[reader]))
    yield reader
    metrics.install(None)


def _points(reader: InMemoryMetricReader) -> dict[str, list[MetricPoint]]:
    """Every data point the reader holds, by metric name: (attributes, value). A histogram's value
    is its count."""
    data: Any = reader.get_metrics_data()
    found: dict[str, list[MetricPoint]] = {}
    for resource in data.resource_metrics:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                for point in metric.data.data_points:
                    value = point.count if hasattr(point, "count") else point.value
                    found.setdefault(metric.name, []).append(
                        (dict(point.attributes or {}), float(value))
                    )
    return found


def _total(points: list[MetricPoint], **labels: str) -> float:
    return sum(
        value for attrs, value in points if all(attrs.get(k) == v for k, v in labels.items())
    )


def _chain(failing: bool) -> dict[str, Any]:
    middle = node("b", outcome="fail", error_class="boom") if failing else node("b", output="B")
    return graph(
        [node("a", output="A"), middle, node("c", output="C")],
        [edge("e_ab", "a", "b"), edge("e_bc", "b", "c")],
    )


async def test_metrics_count_a_run_and_carry_only_the_allowed_labels(
    metric_reader: InMemoryMetricReader,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    keyring: Keyring,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
) -> None:
    harness = EngineHarness(
        db, node_registry, expressions, scripted_policy(scripted_http, fake_dns), keyring
    )
    run_ids: list[str] = []
    try:
        ws = await workspace_factory.create()
        client = await as_workspace(ws.id, "editor")
        for draft in (_chain(failing=False), _chain(failing=True)):
            workflow_id = await publish_workflow(client, draft)
            response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
            assert response.status_code == 201, response.text
            run_ids.append(response.json()["id"])
        await harness.run_until_idle()
        await harness.worker.observe_queue_depth()
    finally:
        await harness.aclose()

    points = _points(metric_reader)

    # Two Steps of the failing Run claimed (c never runs), three of the other.
    assert _total(points["steps_claimed_total"]) == 5
    assert _total(points["step_queue_lag_seconds"]) == 5
    # Five Attempts: one per claimed Step, the failing one ended as "boom".
    assert _total(points["attempts_total"]) == 5
    assert _total(points["attempts_total"], error_class="boom") == 1
    assert _total(points["attempts_total"], error_class="none") == 4
    assert _total(points["step_duration_seconds"]) == 5
    assert _total(points["runs_finished_total"], status="succeeded") == 1
    assert _total(points["runs_finished_total"], status="failed") == 1

    # The queue depth gauge reports the three statuses, and nothing is left queued at the end.
    depth = {attrs["status"]: value for attrs, value in points["queue_depth"]}
    assert set(depth) == {"queued", "waiting", "running"}
    assert all(value == 0 for value in depth.values())

    # The label contract: each metric carries exactly its allowed label keys, and no label value
    # is a Run id (which would make the labels per-Run).
    for name, found in points.items():
        assert name in metrics.LABELS, name
        for attrs, _value in found:
            assert set(attrs) == metrics.LABELS[name], (name, attrs)
            assert not any(value in run_ids for value in attrs.values()), (name, attrs)


async def test_a_lapsed_lease_is_counted_as_a_lease_expiry_and_an_expired_attempt(
    metric_reader: InMemoryMetricReader,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    keyring: Keyring,
) -> None:
    harness = EngineHarness(db, node_registry, expressions, STRICT_POLICY, keyring)
    recoverer = harness.new_worker("recoverer")
    calls: list[int] = []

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
        HookNode.hook = hook
        try:
            await harness.run_until_idle()
        finally:
            HookNode.hook = None
    finally:
        await harness.aclose()

    points = _points(metric_reader)
    assert _total(points["lease_expired_total"]) == 1
    assert _total(points["attempts_total"], error_class="lease_expired") == 1
    assert _total(points["attempts_total"], error_class="none") == 1
    assert _total(points["runs_finished_total"], status="succeeded") == 1


def test_no_exporter_is_built_when_no_otel_endpoint_is_set() -> None:
    telemetry = build_telemetry({})
    assert telemetry.tracer_provider is None
    assert telemetry.meter_provider is None


def test_an_empty_endpoint_counts_as_unset() -> None:
    assert not traces_enabled({"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "  "})
    assert not metrics_enabled({"OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": ""})


def test_the_generic_endpoint_enables_both_signals_and_the_specific_one_enables_its_own() -> None:
    generic = {"OTEL_EXPORTER_OTLP_ENDPOINT": "https://otlp.example.invalid"}
    assert traces_enabled(generic)
    assert metrics_enabled(generic)

    traces_only = {"OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "https://otlp.example.invalid"}
    assert traces_enabled(traces_only)
    assert not metrics_enabled(traces_only)


def test_a_json_line_carries_the_bound_fields_and_omits_the_unbound_ones() -> None:
    install_log_context()
    run_id, step_id = uuid.uuid4(), uuid.uuid4()
    logger = logging.getLogger("autoworkflows.test.json")
    with step_context(run_id, step_id):
        set_attempt(2)
        inside = logger.makeRecord(
            "autoworkflows.test.json", logging.INFO, __file__, 1, "in", (), None
        )
    outside = logger.makeRecord(
        "autoworkflows.test.json", logging.WARNING, __file__, 1, "out", (), None
    )

    line = json.loads(JsonFormatter().format(inside))
    assert line["message"] == "in"
    assert line["level"] == "INFO"
    assert line["logger"] == "autoworkflows.test.json"
    assert line["run_id"] == str(run_id)
    assert line["step_id"] == str(step_id)
    assert line["attempt"] == 2
    assert line["trace_id"] == trace_id_hex(run_id)
    assert len(line["trace_id"]) == 32
    assert "timestamp" in line

    bare = json.loads(JsonFormatter().format(outside))
    assert not {"run_id", "step_id", "attempt", "trace_id"} & set(bare)


async def test_a_log_line_emitted_inside_a_node_carries_the_four_fields(
    caplog: pytest.LogCaptureFixture,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    db: TestDatabase,
    node_registry: NodeRegistry,
    expressions: Expressions,
    keyring: Keyring,
) -> None:
    install_log_context()
    harness = EngineHarness(db, node_registry, expressions, STRICT_POLICY, keyring)
    marker = f"inside-node-{uuid.uuid4()}"

    async def hook(ctx: StepContext) -> NodeResult:
        logging.getLogger("autoworkflows.test.node").info(marker)
        return Complete(output="done")

    try:
        ws = await workspace_factory.create()
        client = await as_workspace(ws.id, "editor")
        workflow_id = await publish_workflow(client, graph([node("a", HookNode.type)]))
        response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
        assert response.status_code == 201, response.text
        run_id = response.json()["id"]
        HookNode.hook = hook
        caplog.set_level(logging.INFO)
        try:
            await harness.run_until_idle()
        finally:
            HookNode.hook = None
    finally:
        await harness.aclose()

    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    step_id = next(step["id"] for step in steps if step["node_key"] == "a")

    matches = [record for record in caplog.records if record.getMessage() == marker]
    assert len(matches) == 1
    record: Any = matches[0]
    assert record.run_id == run_id
    assert record.step_id == step_id
    assert record.attempt == 1
    assert record.trace_id == trace_id_hex(uuid.UUID(run_id))
