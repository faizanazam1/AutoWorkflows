"""Starter workflows: a gallery of working examples, and creating a Workflow from one.

The starters themselves are in `api/starters.py`. Creating one makes a new Workflow with the
starter's Draft. If the starter calls other starters as Sub-workflows, those are created and
published first, because a Sub-workflow can call only a published Workflow. The new Workflow is
left as a Draft for the user to publish.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.bodies import pin_bodies
from autoworkflows.api.context import RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.problems import ProblemError
from autoworkflows.api.quotas import ensure_workflow_room
from autoworkflows.api.routes.workflow_versions import content_hash
from autoworkflows.api.routes.workflows import _COLUMNS, _analyze_draft
from autoworkflows.api.starters import SAMPLES, STARTERS_BY_KEY, SampleWorkflow
from autoworkflows.domain.graph import Graph
from autoworkflows.infra.audit import write_audit
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, workflow_versions, workflows
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import NodeRegistry, RegistryCatalog

router = APIRouter(tags=["starters"])


class Starter(BaseModel):
    key: str
    name: str
    description: str
    # Names of the other starters it calls. They are created with it.
    requires: list[str]
    node_count: int


def _outline(sample: SampleWorkflow) -> Starter:
    # The Draft is built with placeholder ids only to count its Nodes.
    placeholder = {key: uuid.UUID(int=0) for key in sample.requires}
    return Starter(
        key=sample.key,
        name=sample.name,
        description=sample.description,
        requires=[STARTERS_BY_KEY[key].name for key in sample.requires],
        node_count=len(sample.build(placeholder)["nodes"]),
    )


@router.get("/starters", response_model=list[Starter])
async def list_starters(_ctx: RequestContextDep) -> list[Starter]:
    return [_outline(sample) for sample in SAMPLES]


async def _create(
    conn: AsyncConnection,
    request: Request,
    workspace_id: uuid.UUID,
    sample: SampleWorkflow,
    made: dict[str, uuid.UUID],
    *,
    publish: bool,
    actor: str,
) -> uuid.UUID:
    """Create one starter's Workflow (and, first, those it calls). Returns its id."""
    for key in sample.requires:
        if key not in made:
            made[key] = await _create(
                conn, request, workspace_id, STARTERS_BY_KEY[key], made, publish=True, actor=actor
            )
    draft = sample.build(made)
    # A starter that fails validation is a bug in api/starters.py, not a user error.
    issues = _analyze_draft(request, draft)
    if issues:
        raise RuntimeError(f"starter {sample.key!r} is invalid: {issues}")
    await ensure_workflow_room(conn, request, workspace_id)
    workflow_id = new_id()
    await conn.execute(
        insert(workflows).values(
            id=workflow_id,
            workspace_id=workspace_id,
            name=sample.name,
            draft=draft,
            output_expression=sample.output_expression,
        )
    )
    await write_audit(
        conn,
        workspace_id=workspace_id,
        actor=actor,
        action="workflow.created_from_starter",
        target_type="workflow",
        target_id=str(workflow_id),
        diff={"starter": sample.key},
    )
    if publish:
        registry: NodeRegistry = request.app.state.node_registry
        catalog = RegistryCatalog(registry)
        # Same steps as Publish: pin the Body Workflows, then store the Version.
        body_versions = await pin_bodies(
            conn, root_workflow_id=workflow_id, graph=Graph.model_validate(draft), catalog=catalog
        )
        version_id = new_id()
        await conn.execute(
            insert(workflow_versions).values(
                id=version_id,
                workspace_id=workspace_id,
                workflow_id=workflow_id,
                version_no=1,
                kind="published",
                graph=draft,
                content_hash=content_hash(draft, sample.output_expression, body_versions),
                output_expression=sample.output_expression,
                body_versions=body_versions,
            )
        )
        await conn.execute(
            update(workflows)
            .where(workflows.c.id == workflow_id)
            .values(active_version_id=version_id, updated_at=APP_NOW)
        )
        await write_audit(
            conn,
            workspace_id=workspace_id,
            actor=actor,
            action="workflow.published",
            target_type="workflow",
            target_id=str(workflow_id),
            diff={"version_no": 1, "version_id": str(version_id)},
        )
    made[sample.key] = workflow_id
    return workflow_id


@router.post("/starters/{key}/workflows", status_code=201)
async def create_from_starter(
    key: str, request: Request, ctx: RequestContextDep, engine: EngineDep
) -> dict[str, Any]:
    """Create a new Workflow from a starter. Returns it like POST /workflows does, plus
    `also_created`: the other Workflows made and published for it."""
    sample = STARTERS_BY_KEY.get(key)
    if sample is None:
        raise ProblemError(404, "not_found", "Starter workflow not found")
    made: dict[str, uuid.UUID] = {}
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        workflow_id = await _create(
            conn, request, ctx.workspace_id, sample, made, publish=False, actor=ctx.actor
        )
        row = (
            (await conn.execute(select(*_COLUMNS).where(workflows.c.id == workflow_id)))
            .mappings()
            .one()
        )
        extra = [
            {"id": made[dep], "name": STARTERS_BY_KEY[dep].name}
            for dep in made
            if made[dep] != workflow_id
        ]
    return {**dict(row), "draft_issues": [], "also_created": extra}
