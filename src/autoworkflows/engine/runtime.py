"""Executing one claimed Step: begin the Attempt, run the executor, complete the Step.

Each database access is its own short transaction on the aw_engine engine. The executor runs
between them with no connection held, and never touches the database or the clock.

Order inside one Attempt: resolve Templates in the config, validate it into the Node's Config,
store the resolved config as the Step's input (the raw config when resolution itself fails),
then execute. A failure before execute completes the Step as a fatal Fail.

Redaction (engine/redaction.py): the Attempt's Redactor registers each credential the executor
fetches. The result is scrubbed before completion, so the Step's output, error and attempt
message never hold a secret. The stored input was written before the fetch, so when a secret
was registered and it appears in the input, the input is rewritten (fenced on the lease) before
completion. The input can contain a secret only when the author typed the value into the config.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.domain.expression_data import build_expression_data
from autoworkflows.domain.graph import Graph, RetrySpec
from autoworkflows.engine.credentials import EngineCredentials
from autoworkflows.engine.logs import LogBuffer, flush_periodically
from autoworkflows.engine.queue import ClaimedStep, begin_attempt
from autoworkflows.engine.redaction import Redactor
from autoworkflows.engine.trace_export import export_attempt, export_run
from autoworkflows.engine.transitions import complete_step
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import UNDEFINED, ExpressionError, Expressions
from autoworkflows.infra.schema import runs, step_runs, workflow_versions
from autoworkflows.infra.templates import TemplateError, resolve_config
from autoworkflows.infra.tracing import RunTracing
from autoworkflows.nodes.registry import NodeRegistry
from autoworkflows.nodes.sdk import (
    Complete,
    CredentialsPort,
    CredentialUnreadable,
    ExpressionFailed,
    Fail,
    HttpClientPort,
    LogSink,
    MissingCredential,
    NodeResult,
    NodeType,
    RetryPolicy,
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
    # The Node's own retry override from the graph, or None for the Node type's default.
    retry: RetrySpec | None = None


def retry_policy(spec: RetrySpec | None, node_cls: type[NodeType] | None) -> RetryPolicy:
    """The policy a Step retries under: the Node's override, else its type's default. An unknown
    Node type gets one Attempt (it fails before it can run anyway)."""
    if spec is not None:
        return RetryPolicy(spec.max_attempts, spec.base_delay_s, spec.max_delay_s)
    if node_cls is not None:
        return node_cls.default_retry
    return RetryPolicy(max_attempts=1)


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
            select(
                step_runs.c.node_key, step_runs.c.status, step_runs.c.output, step_runs.c.handled
            ).where(step_runs.c.run_id == claimed.run_id)
        )
    ).all()
    # A handled failure's output is its error object (ticket 21), so downstream Nodes can read it.
    outputs = {
        key: output
        for key, status, output, handled in rows
        if status == "succeeded" or (status == "failed" and handled)
    }
    data = build_expression_data(
        run.trigger_payload, outputs, [key for key, _status, _output, _handled in rows]
    )
    return StepInputs(
        raw_config=node.config, lineage_id=run.lineage_id, data=data, retry=node.retry
    )


async def run_claimed_step(
    engine: AsyncEngine,
    api_engine: AsyncEngine,
    keyring: Keyring,
    registry: NodeRegistry,
    expressions: Expressions,
    http: HttpClientPort,
    claimed: ClaimedStep,
    tracing: RunTracing | None = None,
) -> None:
    """Run one Step from its claim to its completion. Fenced-out Steps are dropped silently.

    `api_engine` (role aw_api) and `keyring` are for credentials: the executor reads them under
    RLS and decrypts them (engine/credentials.py). `tracing` (None: no spans) is called after
    the completion transaction commits (engine/trace_export.py).
    """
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
    redactor = Redactor()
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
            redactor=redactor,
        )
        credentials = EngineCredentials(api_engine, keyring, redactor, claimed.workspace_id)
        stop_flushing = asyncio.Event()
        flusher = asyncio.create_task(flush_periodically(engine, logs, stop_flushing))
        try:
            result = await _execute(
                outcome, claimed, inputs, expressions, http, logs.add, credentials, redactor
            )
        finally:
            stop_flushing.set()
            await flusher
            await logs.seal(engine)
    if redactor.has_secrets:
        scrubbed_input = redactor.scrub(stored_input)
        if scrubbed_input != stored_input:
            await _store_scrubbed_input(engine, claimed, scrubbed_input)
    async with engine.begin() as conn:
        completion = await complete_step(
            conn,
            claimed,
            _scrub_result(redactor, result),
            retry_policy(inputs.retry, node_cls),
        )
    if tracing is not None and completion != "fenced":
        await export_attempt(engine, tracing, claimed)
        if completion == "finalized":
            await export_run(engine, tracing, claimed.run_id)


async def _store_scrubbed_input(
    engine: AsyncEngine, claimed: ClaimedStep, scrubbed: dict[str, Any]
) -> None:
    """Rewrite the Step's stored input with its secrets scrubbed. Fenced on the lease, and it
    takes the Run lock first, like every transaction that touches a Run and its Steps."""
    async with engine.begin() as conn:
        await conn.execute(select(runs.c.id).where(runs.c.id == claimed.run_id).with_for_update())
        await conn.execute(
            update(step_runs)
            .where(
                step_runs.c.id == claimed.id,
                step_runs.c.lease_id == claimed.lease_id,
                step_runs.c.status == "running",
            )
            .values(input=scrubbed)
        )


def _scrub_result(redactor: Redactor, result: NodeResult) -> NodeResult:
    """The result with every registered secret removed from its text and JSON values."""
    if not redactor.has_secrets:
        return result
    if isinstance(result, Fail):
        return replace(
            result,
            error_class=redactor.scrub_text(result.error_class),
            message=redactor.scrub_text(result.message),
        )
    if isinstance(result, Complete):
        return replace(result, output=redactor.scrub(result.output))
    # The only remaining NodeResult is Suspend: its state and children may hold data too.
    return replace(
        result,
        state=redactor.scrub(result.state),
        spawn_children=redactor.scrub(result.spawn_children),
    )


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
            literal_fields=node_cls.literal_fields,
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
    credentials: CredentialsPort,
    redactor: Redactor,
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
        credentials=credentials,
    )
    try:
        result = await ready.node_cls().execute(ctx, ready.config)
    except ExpressionFailed as exc:
        return Fail(exc.code, exc.message, retryable=False)
    except MissingCredential:
        return Fail("missing_credential", "the credential does not exist in this workspace", False)
    except CredentialUnreadable:
        return Fail("credential_unreadable", "the credential could not be decrypted", False)
    except Exception as exc:
        # An unexpected error is retryable (spec "Retries and error classification"). The log
        # line carries the type and the scrubbed message, not the traceback: the message of an
        # exception can contain a secret the executor was handed.
        message = redactor.scrub_text(str(exc))
        logger.error("step %s raised %s: %s", claimed.id, type(exc).__name__, message)
        return Fail("unexpected_error", message, retryable=True)

    result = _scrub_result(redactor, result)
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
