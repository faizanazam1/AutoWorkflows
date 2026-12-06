"""Guest Workspace setup (spec "Auth, API keys and API", Guest Workspace; "Demo and onboarding").

`seed_guest_workspace` runs inside the transaction that creates a Guest Workspace. It adds the
sample Workflows (api/guest_samples.py), each one published. A sample goes through the same
checks as Publish: the Draft is validated, Body Workflows are pinned, and the Version gets the
same content hash, so a sample behaves exactly like one the guest published by hand.
"""

import json
import uuid

from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.bodies import pin_bodies
from autoworkflows.api.guest_samples import SAMPLES
from autoworkflows.api.routes.workflow_versions import content_hash
from autoworkflows.domain.graph import Graph
from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import validate_graph
from autoworkflows.infra.audit import write_audit
from autoworkflows.infra.expression_references import JsonataReferences
from autoworkflows.infra.expressions import ExpressionError, Expressions
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, workflow_versions, workflows
from autoworkflows.nodes.registry import NodeRegistry, RegistryCatalog


async def seed_guest_workspace(
    conn: AsyncConnection,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    registry: NodeRegistry,
    expressions: Expressions,
    quotas: Quotas,
) -> None:
    """Add the sample Workflows, published, to a new Guest Workspace.

    A sample that fails validation is a bug in guest_samples.py, so it raises and the Guest
    Workspace is not created at all.
    """
    if len(SAMPLES) > quotas.workflows:
        raise RuntimeError("the sample Workflows exceed the Workflow quota")
    catalog = RegistryCatalog(registry)
    analyzer = JsonataReferences(expressions)
    ids: dict[str, uuid.UUID] = {}
    for sample in SAMPLES:
        draft = sample.build(ids)
        try:
            expressions.parse(sample.output_expression)
        except ExpressionError as exc:
            raise RuntimeError(f"sample {sample.key!r} has a bad output expression") from exc
        raw_size = len(json.dumps(draft, separators=(",", ":")).encode("utf-8"))
        _, issues = validate_graph(
            draft,
            catalog,
            raw_size_bytes=raw_size,
            analyzer=analyzer,
            node_quota=quotas.nodes_per_workflow,
        )
        if issues:
            problems = [issue.to_dict() for issue in issues]
            raise RuntimeError(f"sample {sample.key!r} is invalid: {problems}")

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
        body_versions = await pin_bodies(
            conn,
            root_workflow_id=workflow_id,
            graph=Graph.model_validate(draft),
            catalog=catalog,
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
                created_by=user_id,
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
            actor_user_id=user_id,
            actor_api_key_id=None,
            action="workflow.published",
            target_type="workflow",
            target_id=str(workflow_id),
            diff={"version_no": 1, "version_id": str(version_id)},
        )
        ids[sample.key] = workflow_id
