"""Executing one claimed Step: begin the Attempt, run the executor, complete the Step.

Each database access is its own short transaction on the aw_engine engine. The executor runs
between them with no connection held, and never touches the database or the clock.

Order inside one Attempt: resolve Templates in the config, validate it into the Node's Config,
store the resolved config as the Step's input (the raw config when resolution itself fails),
then execute. A failure before execute completes the Step as a fatal Fail.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.domain.expression_data import build_expression_data
from autoworkflows.domain.graph import Graph
from autoworkflows.engine.logs import LogBuffer, flush_periodically
from autoworkflows.engine.queue import ClaimedStep, begin_attempt
from autoworkflows.engine.transitions import complete_step
from autoworkflows.infra.expressions import UNDEFINED, ExpressionError, Expressions
from autoworkflows.infra.schema import runs, step_runs, workflow_versions
from autoworkflows.infra.templates import TemplateError, resolve_config
from autoworkflows.nodes.registry import NodeRegistry
from autoworkflows.nodes.sdk import (
    Complete,
    ExpressionFailed,
    Fail,
    HttpClientPort,
    LogSink,
    NodeResult,
    NodeType,
    StepContext,
)

logger = logging.getLogger("autoworkflows.engine")

MAX_OUTPUT_BYTES = 256 * 1024


@dataclass(frozen=True)
class StepInputs:
    """What the executor is given, read at claim time."""

    raw_config: dict[str, Any]
    lineage_id: uuid.UUID
    # The expression input {"trigger": ..., "steps": {key: {"output": ...}}} for this Step.
    data: dict[str, Any]


@dataclass(frozen=True)
class _Ready:
    """A Step whose config resolved and validated, so execute can run."""

    node_cls: type[NodeType]
    config: BaseModel


async def load_step_inputs(conn: AsyncConnection, claimed: ClaimedStep) -> StepInputs:
    run = (
        await conn.execute(
            select(runs.c.trigger_payload, runs.c.lineage_id, runs.c.workflow_version_id).where(
                runs.c.id == claimed.run_id
            )
        )
    ).one()
    graph_json = (
        await conn.execute(
            select(workflow_versions.c.graph).where(
                workflow_versions.c.id == run.workflow_version_id
            )
        )
    ).scalar_one()
    graph = Graph.model_validate(graph_json)
    node = next(n for n in graph.nodes if n.key == claimed.node_key)

    # Every Node key appears, so a Step that did not run reads as {"output": null}.
    rows = (
        await conn.execute(
            select(step_runs.c.node_key, step_runs.c.status, step_runs.c.output).where(
                step_runs.c.run_id == claimed.run_id
            )
        )
    ).all()
    outputs = {key: output for key, status, output in rows if status == "succeeded"}
    data = build_expression_data(
        run.trigger_payload, outputs, [key for key, _status, _output in rows]
    )
    return StepInputs(raw_config=node.config, lineage_id=run.lineage_id, data=data)


async def run_claimed_step(
    engine: AsyncEngine,
    registry: NodeRegistry,
    expressions: Expressions,
    http: HttpClientPort,
    claimed: ClaimedStep,
) -> None:
    """Run one Step from its claim to its completion. Fenced-out Steps are dropped silently."""
    async with engine.begin() as conn:
        inputs = await load_step_inputs(conn, claimed)

    node_cls = registry.get(claimed.node_type, claimed.type_version)
    stored_input, outcome = await _prepare(node_cls, claimed, inputs, expressions)

    async with engine.begin() as conn:
        attempt = await begin_attempt(conn, claimed, input=stored_input)
    if attempt is None:
        logger.info("step %s lost its lease before the attempt began", claimed.id)
        return

    claimed = replace(claimed, attempt=attempt)
    if isinstance(outcome, Fail):
        result: NodeResult = outcome
    else:
        # The Attempt's log lines are flushed while the executor runs, and once more before the
        # completion transaction, so they are in the timeline before the Step's status change.
        logs = LogBuffer(
            run_id=claimed.run_id,
            workspace_id=claimed.workspace_id,
            step_id=claimed.id,
            node_key=claimed.node_key,
            attempt=attempt,
        )
        stop_flushing = asyncio.Event()
        flusher = asyncio.create_task(flush_periodically(engine, logs, stop_flushing))
        try:
            result = await _execute(outcome, claimed, inputs, expressions, http, logs.add)
        finally:
            stop_flushing.set()
            await flusher
            await logs.seal(engine)
    async with engine.begin() as conn:
        await complete_step(conn, claimed, result)


async def _prepare(
    node_cls: type[NodeType] | None,
    claimed: ClaimedStep,
    inputs: StepInputs,
    expressions: Expressions,
) -> tuple[dict[str, Any], Fail | _Ready]:
    """Resolve Templates, then validate. Returns the input to store on the Step, and either the
    fatal Fail that ends the Step before execute, or the Node ready to execute."""
    if node_cls is None:
        return inputs.raw_config, Fail(
            "unknown_node_type",
            f"node type {claimed.node_type!r} version {claimed.type_version} is not registered",
        )
    try:
        resolved = await resolve_config(
            inputs.raw_config,
            inputs.data,
            expressions,
            expression_fields=node_cls.expression_fields,
        )
    except TemplateError as exc:
        return inputs.raw_config, Fail(exc.code, exc.message, retryable=False)
    try:
        config = node_cls.Config.model_validate(resolved)
    except ValidationError as exc:
        return resolved, Fail("invalid_config", str(exc), retryable=False)
    return resolved, _Ready(node_cls=node_cls, config=config)


def _evaluator(expressions: Expressions, data: dict[str, Any]) -> Callable[[str], Awaitable[Any]]:
    """The StepContext.evaluate for one Step: its expression data, with errors as SDK errors."""

    async def evaluate(expr: str) -> Any:
        try:
            value = await expressions.evaluate(expr, data)
        except ExpressionError as exc:
            raise ExpressionFailed(exc.code, exc.message) from exc
        return None if value is UNDEFINED else value

    return evaluate


def _evaluator_with(expressions: Expressions) -> Callable[[str, Any], Awaitable[Any]]:
    """The StepContext.evaluate_with: the same rules as evaluate, against data the executor
    supplies (a Node may evaluate its own result, such as the HTTP Node's `select`)."""

    async def evaluate_with(expr: str, data: Any) -> Any:
        try:
            value = await expressions.evaluate(expr, data)
        except ExpressionError as exc:
            raise ExpressionFailed(exc.code, exc.message) from exc
        return None if value is UNDEFINED else value

    return evaluate_with


async def _execute(
    ready: _Ready,
    claimed: ClaimedStep,
    inputs: StepInputs,
    expressions: Expressions,
    http: HttpClientPort,
    log: LogSink,
) -> NodeResult:
    ctx = StepContext(
        run_id=claimed.run_id,
        step_id=claimed.id,
        workspace_id=claimed.workspace_id,
        node_key=claimed.node_key,
        attempt=claimed.attempt,
        idempotency_key=f"{inputs.lineage_id}:{claimed.node_key}",
        trigger=inputs.data["trigger"],
        steps=inputs.data["steps"],
        evaluate=_evaluator(expressions, inputs.data),
        http=http,
        evaluate_with=_evaluator_with(expressions),
        log=log,
    )
    try:
        result = await ready.node_cls().execute(ctx, ready.config)
    except ExpressionFailed as exc:
        return Fail(exc.code, exc.message, retryable=False)
    except Exception as exc:
        # Retries arrive with ticket 22; until then an unexpected error fails the Step.
        logger.exception("step %s raised", claimed.id)
        return Fail("unexpected_error", str(exc), retryable=True)

    if isinstance(result, Complete) and result.port not in ready.node_cls.ports:
        return Fail("invalid_port", f"node emitted port {result.port!r}, which it does not declare")
    if isinstance(result, Complete):
        return _check_output_size(result)
    return result


def _check_output_size(result: Complete) -> NodeResult:
    """A Step's output is stored as JSON, so it is limited by its JSON size (spec: "Data limits
    and storage")."""
    try:
        size = len(json.dumps(result.output, separators=(",", ":")).encode())
    except (TypeError, ValueError) as exc:
        return Fail("output_not_json", f"Step output is not JSON: {exc}", retryable=False)
    if size > MAX_OUTPUT_BYTES:
        return Fail(
            "output_too_large",
            f"Step output is {size} bytes; the limit is {MAX_OUTPUT_BYTES}",
            retryable=False,
        )
    return result
