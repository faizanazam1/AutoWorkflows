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
import math
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, replace
from typing import Any, cast

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.domain.expression_data import build_expression_data
from autoworkflows.domain.graph import Graph, RetrySpec
from autoworkflows.engine.credentials import EngineCredentials
from autoworkflows.engine.email import (
    EmailService,
    EngineEmail,
    EngineSideEffects,
    UnconfiguredEmail,
)
from autoworkflows.engine.heartbeat import HEARTBEAT_INTERVAL_S, hold_lease
from autoworkflows.engine.logs import LogBuffer, flush_periodically
from autoworkflows.engine.queue import ClaimedStep, begin_attempt, defer_step
from autoworkflows.engine.redaction import Redactor
from autoworkflows.engine.trace_export import observe_attempt, observe_run
from autoworkflows.engine.transitions import complete_step
from autoworkflows.engine.waits import SealedUrl, WaitToken, new_wait_token, open_resume_url
from autoworkflows.infra import metrics
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.expressions import UNDEFINED, ExpressionError, Expressions
from autoworkflows.infra.failpoints import failpoint
from autoworkflows.infra.http import SsrfPolicy
from autoworkflows.infra.logging_setup import set_attempt
from autoworkflows.infra.rate_limits import take_token
from autoworkflows.infra.schema import runs, step_runs, workflow_versions
from autoworkflows.infra.templates import TemplateError, resolve_config
from autoworkflows.infra.tracing import RunTracing
from autoworkflows.nodes.registry import NodeRegistry
from autoworkflows.nodes.sdk import (
    Complete,
    CredentialsPort,
    CredentialUnreadable,
    EmailPort,
    ExpressionFailed,
    Fail,
    HttpClientPort,
    LogSink,
    MissingCredential,
    NodeResult,
    NodeType,
    RetryPolicy,
    SideEffectPort,
    StepContext,
    Suspend,
)
from autoworkflows.runs.error_workflow import ErrorWorkflowContext
from autoworkflows.runs.quotas import take_step_slot

logger = logging.getLogger("autoworkflows.engine")

MAX_OUTPUT_BYTES = 256 * 1024


# A Node's execution timeout when its graph spec does not set one (spec: default 30 s, max 5 min).
DEFAULT_TIMEOUT_S = 30


@dataclass(frozen=True)
class StepInputs:
    """What the executor is given, read at claim time."""

    raw_config: dict[str, Any]
    lineage_id: uuid.UUID
    # The expression input {"trigger": ..., "steps": {key: {"output": ...}}} for this Step.
    data: dict[str, Any]
    # The Node's own retry override from the graph, or None for the Node type's default.
    retry: RetrySpec | None = None
    # Seconds the executor may run before the Attempt times out (retryable).
    timeout_s: int = DEFAULT_TIMEOUT_S
    # The Step's resume (None before a suspend, then {reason, payload}) and the state its suspend
    # stored (ticket 48). Both are read under the claim's lease.
    resume: dict[str, Any] | None = None
    state: Any = None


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


async def load_step_inputs(
    conn: AsyncConnection, claimed: ClaimedStep, keyring: Keyring
) -> StepInputs:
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
                step_runs.c.id,
                step_runs.c.node_key,
                step_runs.c.status,
                step_runs.c.output,
                step_runs.c.handled,
                step_runs.c.resume_url_key_version,
                step_runs.c.resume_url_nonce,
                step_runs.c.resume_url_ciphertext,
            ).where(step_runs.c.run_id == claimed.run_id)
        )
    ).all()
    # A handled failure's output is its error object (ticket 21), so downstream Nodes can read it.
    outputs = {
        key: output
        for _id, key, status, output, handled, *_sealed in rows
        if status == "succeeded" or (status == "failed" and handled)
    }
    # A waiting Wait exposes its resume URL to Steps that run meanwhile (ticket 49).
    resume_urls: dict[str, str] = {}
    for step_id, key, status, _output, _handled, key_version, nonce, ciphertext in rows:
        if status != "waiting" or key_version is None or nonce is None or ciphertext is None:
            continue
        url = open_resume_url(
            keyring,
            claimed.workspace_id,
            step_id,
            SealedUrl(key_version=key_version, nonce=nonce, ciphertext=ciphertext),
        )
        if url is not None:
            resume_urls[key] = url
    data = build_expression_data(
        run.trigger_payload,
        outputs,
        [row[1] for row in rows],
        resume_urls,
    )
    step = (
        await conn.execute(
            select(step_runs.c.resume, step_runs.c.state).where(step_runs.c.id == claimed.id)
        )
    ).one()
    return StepInputs(
        raw_config=node.config,
        lineage_id=run.lineage_id,
        data=data,
        retry=node.retry,
        timeout_s=node.timeout_s if node.timeout_s is not None else DEFAULT_TIMEOUT_S,
        resume=step.resume,
        state=step.state,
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
    *,
    heartbeat_interval_s: float = HEARTBEAT_INTERVAL_S,
    email: EmailService | None = None,
    policy: SsrfPolicy,
    error_workflow: ErrorWorkflowContext,
    public_base_url: str,
) -> None:
    """Run one Step from its claim to its completion. Fenced-out Steps are dropped silently.

    `policy` is the Worker's outbound network policy: an `smtp` Credential's host is checked
    against it (ticket 10).

    `api_engine` (role aw_api) and `keyring` are for credentials: the executor reads them under
    RLS and decrypts them (engine/credentials.py). `tracing` (None: no spans) is called after
    the completion transaction commits (engine/trace_export.py). While the executor runs, the
    lease is renewed every `heartbeat_interval_s`; if it is lost, the result is dropped.

    A claim that recovered an expired lease first closes the lapsed Attempt (see
    engine/queue.py begin_attempt). With no Attempts left, the Step fails as `lease_expired`
    without running the executor.
    """
    failpoint("after_claim")
    async with engine.begin() as conn:
        inputs = await load_step_inputs(conn, claimed, keyring)

    node_cls = registry.get(claimed.node_type, claimed.type_version)
    retry = retry_policy(inputs.retry, node_cls)
    stored_input, outcome = await _prepare(node_cls, claimed, inputs, expressions)

    # The Workspace's Steps quota (ADR-0018) and the outbound rate limit (ticket 38): an empty
    # bucket defers the Step before its Attempt begins, so it costs no Attempt and no retry
    # budget. A Step that failed before execute makes no request, so it draws on no bucket.
    if isinstance(outcome, _Ready):
        wait_s = await _take_outbound_token(engine, claimed, outcome)
        if wait_s is not None:
            async with engine.begin() as conn:
                deferred = await defer_step(conn, claimed, wait_s)
            if deferred:
                metrics.deferred()
            else:
                logger.info("step %s lost its lease before it could be deferred", claimed.id)
            return

    async with engine.begin() as conn:
        begun = await begin_attempt(
            conn, claimed, input=stored_input, max_attempts=retry.max_attempts
        )
    if begun is None:
        logger.info("step %s lost its lease before the attempt began", claimed.id)
        return
    failpoint("after_begin_attempt")
    if begun.recovered_attempt is not None:
        metrics.lease_expired()
        # An exhausted recovery's lapsed Attempt is the one the completion below observes, so it
        # is observed here only when a new Attempt follows it.
        if not begun.exhausted:
            await observe_attempt(
                engine, tracing, replace(claimed, attempt=begun.recovered_attempt)
            )

    claimed = replace(claimed, attempt=begun.attempt)
    set_attempt(begun.attempt)
    redactor = Redactor()
    result: NodeResult | None
    if begun.exhausted:
        result = Fail(
            "lease_expired", "the worker's lease expired and the Step has no Attempts left"
        )
    elif isinstance(outcome, Fail):
        result = outcome
    else:
        # The Attempt's log lines are flushed while the executor runs, and once more before the
        # completion transaction, so they are in the timeline before the Step's status change.
        logs = LogBuffer(
            run_id=claimed.run_id,
            workspace_id=claimed.workspace_id,
            step_id=claimed.id,
            node_key=claimed.node_key,
            attempt=begun.attempt,
            redactor=redactor,
        )
        credentials = EngineCredentials(api_engine, keyring, redactor, claimed.workspace_id, http)
        side_effects = EngineSideEffects(api_engine, claimed.workspace_id)
        mail: EmailPort = (
            UnconfiguredEmail() if email is None else EngineEmail(email, policy=policy)
        )
        stop_flushing = asyncio.Event()
        flusher = asyncio.create_task(flush_periodically(engine, logs, stop_flushing))
        try:
            result = await _with_lease(
                engine,
                claimed,
                heartbeat_interval_s,
                _execute(
                    outcome,
                    claimed,
                    inputs,
                    expressions,
                    http,
                    logs.add,
                    credentials,
                    redactor,
                    side_effects,
                    mail,
                ),
            )
        finally:
            stop_flushing.set()
            await flusher
            await logs.seal(engine)
        if result is None:
            # The lease was revoked while this executor ran: recovered by another worker, or its
            # Run cancelled. Its result is dropped, and the heartbeat has said why.
            logger.info("step %s: result dropped after its lease was lost", claimed.id)
            return
        failpoint("after_executor_before_commit")
    if redactor.has_secrets:
        scrubbed_input = redactor.scrub(stored_input)
        if scrubbed_input != stored_input:
            await _store_scrubbed_input(engine, claimed, scrubbed_input)
    # A Wait's one-time token is generated here, by the engine, so executors stay pure (ticket 49).
    wait_token: WaitToken | None = None
    if isinstance(result, Suspend) and result.resume_token:
        wait_token = new_wait_token(public_base_url, keyring, claimed.workspace_id, claimed.id)
    async with engine.begin() as conn:
        completion = await complete_step(
            conn,
            claimed,
            _scrub_result(redactor, result),
            retry,
            error_workflow=error_workflow,
            expressions=expressions,
            wait_token=wait_token,
        )
    if completion != "fenced":
        await observe_attempt(engine, tracing, claimed)
        if completion == "finalized":
            await observe_run(engine, tracing, claimed.run_id)


async def _with_lease(
    engine: AsyncEngine,
    claimed: ClaimedStep,
    interval_s: float,
    work: Coroutine[Any, Any, NodeResult],
) -> NodeResult | None:
    """Run `work` while its lease is renewed. Returns None when the lease was lost before the
    work finished: the work is cancelled, and its result must not be completed."""
    execution = asyncio.create_task(work)
    renewal = asyncio.create_task(hold_lease(engine, claimed, interval_s))
    try:
        await asyncio.wait({execution, renewal}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        renewal.cancel()
        if not execution.done():
            execution.cancel()
        await asyncio.gather(execution, renewal, return_exceptions=True)
    if execution.cancelled():
        return None
    return execution.result()


async def _take_outbound_token(
    engine: AsyncEngine, claimed: ClaimedStep, ready: _Ready
) -> float | None:
    """Take one token from the Workspace's Steps quota (ADR-0018), then from the Step's outbound
    bucket, if its Node type or its config has one. Returns None when the Step may run now,
    otherwise the seconds until a token is available. The outbound bucket's capacity comes from
    the Node (`rate_limit_for`)."""
    async with engine.begin() as conn:
        wait = await take_step_slot(conn, claimed.workspace_id)
    if wait is not None:
        return wait
    key = ready.node_cls.rate_limit_key(ready.config)
    limit = ready.node_cls.rate_limit_for(ready.config)
    if key is None or limit is None:
        return None
    capacity, per_seconds = limit
    async with engine.begin() as conn:
        return await take_token(
            conn, claimed.workspace_id, key, capacity=capacity, per_seconds=per_seconds
        )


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
    side_effects: SideEffectPort,
    mail: EmailPort,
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
        side_effect=side_effects,
        email=mail,
        resume=inputs.resume,
        state=inputs.state,
    )
    try:
        async with asyncio.timeout(inputs.timeout_s):
            result = await _call_node(ready, ctx, claimed, redactor)
    except TimeoutError:
        # Only the timeout itself raises this: _call_node turns every error of the executor into
        # a Fail. A timed-out Attempt is retryable (spec "Retries and error classification").
        return Fail("timeout", f"the Node did not finish within {inputs.timeout_s} s", True)

    result = _scrub_result(redactor, result)
    if isinstance(result, Complete) and result.port not in ready.node_cls.ports:
        return Fail("invalid_port", f"node emitted port {result.port!r}, which it does not declare")
    if isinstance(result, Complete):
        return _check_output_size(result)
    if isinstance(result, Suspend):
        return _check_suspend(result)
    return result


# The longest a Step may wait, the Delay Node's limit (30 days).
MAX_SUSPEND_S = 30 * 24 * 60 * 60


def _is_child_spec(child: object) -> bool:
    """A child is `{item, index, input}` with an integer index (ticket 51)."""
    if not isinstance(child, dict):
        return False
    index = cast("dict[str, object]", child).get("index")
    return isinstance(index, int) and not isinstance(index, bool)


def _check_suspend(result: Suspend) -> NodeResult:
    """A Suspend the engine can complete. A resume token (ticket 49) makes the wake time optional:
    with no timeout the Step waits for its resume. Without a token a Step needs a wake time, or it
    would wait forever. A Suspend that spawns Child Runs (ticket 51) waits for them, so it takes no
    timer and no token; it needs at least one child."""
    if result.spawn_children is not None:
        children = cast("list[object]", result.spawn_children)
        if (
            not children
            or not all(_is_child_spec(child) for child in children)
            or result.wake_at_s is not None
            or result.resume_token
            or result.approval is not None
        ):
            return Fail(
                "invalid_suspend",
                "a Suspend with Child Runs needs children and no timer or token",
                retryable=False,
            )
        return result
    if result.approval is not None and result.resume_token:
        # An approval is decided through the API, so it has no resume URL (ticket 50).
        return Fail(
            "invalid_suspend",
            "a Suspend for an approval takes no resume token",
            retryable=False,
        )
    if result.wake_at_s is None and not result.resume_token and result.approval is None:
        return Fail(
            "invalid_suspend",
            "a Suspend needs a wake time, a resume token or an approval",
            retryable=False,
        )
    if result.wake_at_s is None:
        return result
    if not math.isfinite(result.wake_at_s) or not 0 <= result.wake_at_s <= MAX_SUSPEND_S:
        return Fail(
            "invalid_suspend",
            f"wake_at_s must be between 0 and {MAX_SUSPEND_S} seconds, not {result.wake_at_s!r}",
            retryable=False,
        )
    return result


async def _call_node(
    ready: _Ready, ctx: StepContext, claimed: ClaimedStep, redactor: Redactor
) -> NodeResult:
    """Run the executor. Every error it raises becomes a Fail here, so the only TimeoutError that
    can leave this function is the one the caller's asyncio.timeout raises."""
    try:
        return await ready.node_cls().execute(ctx, ready.config)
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
