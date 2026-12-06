"""Executing one claimed Step: begin the Attempt, run the executor, complete the Step.

Each database access is its own short transaction on the aw_engine engine. The executor runs
between them with no connection held, and never touches the database or the clock.
"""

import logging
import uuid
from dataclasses import dataclass, replace
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.domain.graph import Graph
from autoworkflows.engine.queue import ClaimedStep, begin_attempt
from autoworkflows.engine.transitions import complete_step
from autoworkflows.infra.schema import runs, step_runs, workflow_versions
from autoworkflows.nodes.registry import NodeRegistry
from autoworkflows.nodes.sdk import Complete, Fail, NodeResult, StepContext

logger = logging.getLogger("autoworkflows.engine")


@dataclass(frozen=True)
class StepInputs:
    """What the executor is given, read at claim time."""

    node_config: dict[str, Any]
    lineage_id: uuid.UUID
    trigger: Any
    steps: dict[str, dict[str, Any]]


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
    steps: dict[str, dict[str, Any]] = {
        key: {"output": output if status == "succeeded" else None} for key, status, output in rows
    }
    return StepInputs(
        node_config=resolve_templates(node.config),
        lineage_id=run.lineage_id,
        trigger=run.trigger_payload,
        steps=steps,
    )


def resolve_templates(config: dict[str, Any]) -> dict[str, Any]:
    """Resolve {{ }} Templates in a Node's config before it runs.

    TODO(ticket 15): Templates are resolved here, before execute. Until then the config is
    passed through unchanged.
    """
    return config


async def run_claimed_step(
    engine: AsyncEngine, registry: NodeRegistry, claimed: ClaimedStep
) -> None:
    """Run one Step from its claim to its completion. Fenced-out Steps are dropped silently."""
    async with engine.begin() as conn:
        inputs = await load_step_inputs(conn, claimed)

    async with engine.begin() as conn:
        attempt = await begin_attempt(conn, claimed, input=inputs.node_config)
    if attempt is None:
        logger.info("step %s lost its lease before the attempt began", claimed.id)
        return

    claimed = replace(claimed, attempt=attempt)
    result = await _execute(registry, claimed, inputs)
    async with engine.begin() as conn:
        await complete_step(conn, claimed, result)


async def _execute(registry: NodeRegistry, claimed: ClaimedStep, inputs: StepInputs) -> NodeResult:
    node_cls = registry.get(claimed.node_type, claimed.type_version)
    if node_cls is None:
        return Fail(
            "unknown_node_type",
            f"node type {claimed.node_type!r} version {claimed.type_version} is not registered",
        )
    try:
        config = node_cls.Config.model_validate(inputs.node_config)
    except ValidationError as exc:
        return Fail("invalid_config", str(exc))

    ctx = StepContext(
        run_id=claimed.run_id,
        step_id=claimed.id,
        workspace_id=claimed.workspace_id,
        node_key=claimed.node_key,
        attempt=claimed.attempt,
        idempotency_key=f"{inputs.lineage_id}:{claimed.node_key}",
        trigger=inputs.trigger,
        steps=inputs.steps,
    )
    try:
        result = await node_cls().execute(ctx, config)
    except Exception as exc:
        # Retries arrive with ticket 22; until then an unexpected error fails the Step.
        logger.exception("step %s raised", claimed.id)
        return Fail("unexpected_error", str(exc), retryable=True)

    if isinstance(result, Complete) and result.port not in node_cls.ports:
        return Fail("invalid_port", f"node emitted port {result.port!r}, which it does not declare")
    return result
