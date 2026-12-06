"""Publish, Versions, rollback, enable and disable, and archive (spec: "Versions, Admission and
Workflow settings").

Publish snapshots the Draft into an immutable Workflow Version (`kind=published`) and makes it
the active one. Rollback points `active_version_id` at an older published Version; it creates no
row. Every state change runs in one tenant transaction, and its audit entry is written on the
same connection. The Workflow row is locked FOR UPDATE before any change, so Publish and
rollback serialize and version_no stays gap-free and unique.
"""

import hashlib
import json
import uuid
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.bodies import pin_bodies
from autoworkflows.api.context import EditorContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError
from autoworkflows.api.routes.workflows import _COLUMNS, _validate_draft
from autoworkflows.domain.graph import Graph
from autoworkflows.infra.audit import diff_summary, write_audit
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, users, workflow_versions, workflows
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import RegistryCatalog

router = APIRouter(tags=["workflow versions"])

# Version columns for listings: no graph, so a page stays small.
_VERSION_SUMMARY = (
    workflow_versions.c.id,
    workflow_versions.c.workflow_id,
    workflow_versions.c.version_no,
    workflow_versions.c.kind,
    workflow_versions.c.content_hash,
    workflow_versions.c.created_at,
)
_VERSION_FULL = (
    *_VERSION_SUMMARY,
    workflow_versions.c.graph,
    workflow_versions.c.output_expression,
)


class RollbackRequest(BaseModel):
    version_id: uuid.UUID


class BodyUpdate(BaseModel):
    """A Body Workflow whose active version is not the one this Workflow's active Version pinned."""

    workflow_id: uuid.UUID
    name: str
    pinned_version_no: int
    active_version_no: int


def content_hash(
    graph: Any, output_expression: str | None, body_versions: dict[str, str] | None = None
) -> str:
    """sha256 hex of the canonical JSON of the graph, output expression and pinned Body versions.
    The pins are part of the hash only when there are some, so a Workflow without Body Workflows
    keeps the hash it always had. A test Version is deduplicated by this hash (ticket 46)."""
    content: dict[str, Any] = {"graph": graph, "output_expression": output_expression}
    if body_versions:
        content["body_versions"] = body_versions
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def _lock_workflow(
    conn: AsyncConnection, workflow_id: uuid.UUID, *, allow_archived: bool = False
) -> dict[str, Any]:
    """Lock the Workflow row for the rest of the transaction (Run -> Workflow lock order)."""
    row = (
        (
            await conn.execute(
                select(workflows)
                .where(workflows.c.id == workflow_id)
                # NO KEY UPDATE, the mode admission uses (runs/admission.py lock_workflow).
                .with_for_update(key_share=True)
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ProblemError(404, "not_found", "Workflow not found")
    if row["archived_at"] is not None and not allow_archived:
        raise ProblemError(409, "workflow_archived", "The workflow is archived")
    return dict(row)


async def _workflow_body(conn: AsyncConnection, workflow_id: uuid.UUID) -> dict[str, Any]:
    row = (
        (await conn.execute(select(*_COLUMNS).where(workflows.c.id == workflow_id)))
        .mappings()
        .one()
    )
    return dict(row)


async def _active_version_id(conn: AsyncConnection, workflow_id: uuid.UUID) -> uuid.UUID | None:
    row = (
        await conn.execute(
            select(workflows.c.active_version_id).where(workflows.c.id == workflow_id)
        )
    ).one_or_none()
    if row is None:
        raise ProblemError(404, "not_found", "Workflow not found")
    active: uuid.UUID | None = row[0]
    return active


async def _set_enabled(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    actor_api_key_id: uuid.UUID | None,
    enabled: bool,
) -> None:
    await conn.execute(
        update(workflows)
        .where(workflows.c.id == workflow_id)
        .values(enabled=enabled, updated_at=APP_NOW)
    )
    await write_audit(
        conn,
        workspace_id=workspace_id,
        actor_user_id=actor_user_id,
        actor_api_key_id=actor_api_key_id,
        action="workflow.enabled" if enabled else "workflow.disabled",
        target_type="workflow",
        target_id=str(workflow_id),
        diff={"enabled": {"from": not enabled, "to": enabled}},
    )


@router.post("/workflows/{workflow_id}/publish", status_code=201)
async def publish_workflow(
    workflow_id: uuid.UUID,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        wf = await _lock_workflow(conn, workflow_id)
        # Same validation as the save path. A failing Draft writes nothing.
        _validate_draft(request, wf["draft"])
        # Pin every Body Workflow to its active version (ADR-0009). A refused reference writes
        # nothing: the 422 rolls the transaction back.
        body_versions = await pin_bodies(
            conn,
            root_workflow_id=workflow_id,
            graph=Graph.model_validate(wf["draft"]),
            catalog=RegistryCatalog(request.app.state.node_registry),
        )

        version_no = (
            await conn.execute(
                select(func.coalesce(func.max(workflow_versions.c.version_no), 0) + 1).where(
                    workflow_versions.c.workflow_id == workflow_id,
                    workflow_versions.c.kind == "published",
                )
            )
        ).scalar_one()
        version_id = new_id()
        row = (
            (
                await conn.execute(
                    insert(workflow_versions)
                    .values(
                        id=version_id,
                        workspace_id=ctx.workspace_id,
                        workflow_id=workflow_id,
                        version_no=version_no,
                        kind="published",
                        graph=wf["draft"],
                        content_hash=content_hash(
                            wf["draft"], wf["output_expression"], body_versions
                        ),
                        output_expression=wf["output_expression"],
                        body_versions=body_versions,
                        created_by=ctx.user_id,
                    )
                    .returning(*_VERSION_FULL)
                )
            )
            .mappings()
            .one()
        )
        await conn.execute(
            update(workflows)
            .where(workflows.c.id == workflow_id)
            .values(active_version_id=version_id, updated_at=APP_NOW)
        )
        await write_audit(
            conn,
            workspace_id=ctx.workspace_id,
            actor_user_id=ctx.user_id,
            actor_api_key_id=ctx.api_key_id,
            action="workflow.published",
            target_type="workflow",
            target_id=str(workflow_id),
            diff={"version_no": version_no, "version_id": str(version_id)},
        )
    return dict(row)


@router.get("/workflows/{workflow_id}/versions")
async def list_versions(
    workflow_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    # The author's email comes from a left join: a deleted user leaves the Version without one.
    author_email = users.c.email.label("created_by_email")
    query = (
        select(*_VERSION_SUMMARY, workflow_versions.c.created_by, author_email)
        .select_from(
            workflow_versions.outerjoin(users, users.c.id == workflow_versions.c.created_by)
        )
        .where(
            workflow_versions.c.workflow_id == workflow_id,
            workflow_versions.c.kind == "published",
        )
        .order_by(workflow_versions.c.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        query = query.where(workflow_versions.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        active = await _active_version_id(conn, workflow_id)
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    for row in rows:
        row["is_active"] = row["id"] == active
    return page(rows, limit, lambda row: row["id"])


@router.get("/workflows/{workflow_id}/body-updates", response_model=list[BodyUpdate])
async def body_updates(
    workflow_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> list[dict[str, Any]]:
    """The Body Workflows of this Workflow's active Version whose active Version is now a different
    one (ticket 55). Archived Bodies are left out: publishing would refuse them. Empty when the
    Workflow is not published or has no Body Workflows."""
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        active = await _active_version_id(conn, workflow_id)
        if active is None:
            return []
        pins = (
            await conn.execute(
                select(workflow_versions.c.body_versions).where(workflow_versions.c.id == active)
            )
        ).scalar_one()
        pinned_ids = {uuid.UUID(version) for version in (pins or {}).values()}
        if not pinned_ids:
            return []
        pinned = {
            row.workflow_id: (row.id, row.version_no)
            for row in (
                await conn.execute(
                    select(
                        workflow_versions.c.id,
                        workflow_versions.c.workflow_id,
                        workflow_versions.c.version_no,
                    ).where(workflow_versions.c.id.in_(pinned_ids))
                )
            ).all()
        }
        current = (
            await conn.execute(
                select(
                    workflows.c.id,
                    workflows.c.name,
                    workflows.c.active_version_id,
                    workflow_versions.c.version_no.label("active_version_no"),
                )
                .select_from(
                    workflows.join(
                        workflow_versions,
                        workflow_versions.c.id == workflows.c.active_version_id,
                    )
                )
                .where(
                    workflows.c.id.in_(list(pinned)),
                    workflows.c.archived_at.is_(None),
                )
                .order_by(workflows.c.name, workflows.c.id)
            )
        ).all()
    updates: list[dict[str, Any]] = []
    for row in current:
        pinned_id, pinned_no = pinned[row.id]
        if row.active_version_id == pinned_id:
            continue
        updates.append(
            {
                "workflow_id": row.id,
                "name": row.name,
                "pinned_version_no": pinned_no,
                "active_version_no": row.active_version_no,
            }
        )
    return updates


@router.get("/workflows/{workflow_id}/versions/{version_id}")
async def get_version(
    workflow_id: uuid.UUID,
    version_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    query = select(*_VERSION_FULL).where(
        workflow_versions.c.id == version_id,
        workflow_versions.c.workflow_id == workflow_id,
        workflow_versions.c.kind == "published",
    )
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (await conn.execute(query)).mappings().one_or_none()
        if row is None:
            raise ProblemError(404, "not_found", "Workflow version not found")
        active = await _active_version_id(conn, workflow_id)
    return {**row, "is_active": row["id"] == active}


@router.post("/workflows/{workflow_id}/rollback")
async def rollback_workflow(
    workflow_id: uuid.UUID,
    body: RollbackRequest,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        wf = await _lock_workflow(conn, workflow_id)
        target = (
            await conn.execute(
                select(workflow_versions.c.id).where(
                    workflow_versions.c.id == body.version_id,
                    workflow_versions.c.workflow_id == workflow_id,
                    workflow_versions.c.kind == "published",
                )
            )
        ).one_or_none()
        if target is None:
            raise ProblemError(404, "not_found", "Workflow version not found")

        previous: uuid.UUID | None = wf["active_version_id"]
        if previous != body.version_id:
            await conn.execute(
                update(workflows)
                .where(workflows.c.id == workflow_id)
                .values(active_version_id=body.version_id, updated_at=APP_NOW)
            )
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=ctx.api_key_id,
                action="workflow.rolled_back",
                target_type="workflow",
                target_id=str(workflow_id),
                diff={
                    "from_version_id": str(previous) if previous is not None else None,
                    "to_version_id": str(body.version_id),
                },
            )
        return await _workflow_body(conn, workflow_id)


@router.post("/workflows/{workflow_id}/enable")
async def enable_workflow(
    workflow_id: uuid.UUID,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        wf = await _lock_workflow(conn, workflow_id)
        if wf["active_version_id"] is None:
            raise ProblemError(409, "not_published", "Publish the workflow before enabling it")
        if not wf["enabled"]:
            await _set_enabled(
                conn,
                workspace_id=ctx.workspace_id,
                workflow_id=workflow_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=ctx.api_key_id,
                enabled=True,
            )
        return await _workflow_body(conn, workflow_id)


@router.post("/workflows/{workflow_id}/disable")
async def disable_workflow(
    workflow_id: uuid.UUID,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    # Allowed on an archived Workflow: archiving already disabled it, so this is a no-op there.
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        wf = await _lock_workflow(conn, workflow_id, allow_archived=True)
        if wf["enabled"]:
            await _set_enabled(
                conn,
                workspace_id=ctx.workspace_id,
                workflow_id=workflow_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=ctx.api_key_id,
                enabled=False,
            )
        return await _workflow_body(conn, workflow_id)


@router.delete("/workflows/{workflow_id}", status_code=204)
async def archive_workflow(
    workflow_id: uuid.UUID,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> Response:
    """Soft-delete. Idempotent: archiving an archived Workflow writes nothing."""
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        wf = await _lock_workflow(conn, workflow_id, allow_archived=True)
        if wf["archived_at"] is None:
            await conn.execute(
                update(workflows)
                .where(workflows.c.id == workflow_id)
                .values(archived_at=APP_NOW, enabled=False, updated_at=APP_NOW)
            )
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=ctx.api_key_id,
                action="workflow.archived",
                target_type="workflow",
                target_id=str(workflow_id),
                diff=diff_summary(
                    {"archived": False, "enabled": wf["enabled"]},
                    {"archived": True, "enabled": False},
                ),
            )
    return Response(status_code=204)
