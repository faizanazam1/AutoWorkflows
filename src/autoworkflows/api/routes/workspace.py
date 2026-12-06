"""Workspace settings: read for any role, change for the owner (audited in the same transaction)."""

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.context import OwnerContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.audit import diff_summary, write_audit
from autoworkflows.infra.schema import workflows, workspaces
from autoworkflows.infra.tenancy import tenant_transaction

router = APIRouter(tags=["workspace"])

NAME_LENGTH_CONSTRAINT = "workspaces_name_length_check"
ERROR_WORKFLOW_KEY = "error_workflow_id"


class WorkspaceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Stored in workspaces.error_workflow_id (ticket 29), exposed under settings.
    error_workflow_id: uuid.UUID | None = None


class WorkspacePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    settings: WorkspaceSettings | None = None

    @field_validator("name", mode="before")
    @classmethod
    def _name_not_null(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("name cannot be null")
        return value


def _workspace_body(row: Any) -> dict[str, Any]:
    settings = {**row.settings, ERROR_WORKFLOW_KEY: row.error_workflow_id}
    return {"id": row.id, "name": row.name, "kind": row.kind, "settings": settings}


_COLUMNS = (
    workspaces.c.id,
    workspaces.c.name,
    workspaces.c.kind,
    workspaces.c.settings,
    workspaces.c.error_workflow_id,
)


async def _check_error_workflow(conn: AsyncConnection, workflow_id: uuid.UUID) -> None:
    """The error workflow must be a published, non-archived Workflow of this Workspace. Tenant
    RLS hides other Workspaces' Workflows, so they read as not found. The row is locked shared
    until the transaction ends, so an archive cannot land after this check and before the
    setting is saved."""
    current = (
        await conn.execute(
            select(workflows.c.archived_at, workflows.c.active_version_id)
            .where(workflows.c.id == workflow_id)
            .with_for_update(read=True)
        )
    ).one_or_none()
    if current is None or current.archived_at is not None or current.active_version_id is None:
        raise ProblemError(
            422,
            "error_workflow_invalid",
            "The error workflow must be a published, non-archived workflow of this workspace",
        )


@router.get("/workspace")
async def get_workspace(ctx: RequestContextDep, engine: EngineDep) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (await conn.execute(select(*_COLUMNS))).one_or_none()
    if row is None:
        raise ProblemError(404, "not_found", "Workspace not found")
    return _workspace_body(row)


@router.patch("/workspace")
async def patch_workspace(
    body: WorkspacePatch, ctx: OwnerContextDep, engine: EngineDep
) -> dict[str, Any]:
    patch_settings = (
        body.settings.model_dump(mode="json", exclude_unset=True) if body.settings else {}
    )
    try:
        async with tenant_transaction(engine, ctx.workspace_id) as conn:
            row = (
                await conn.execute(
                    select(*_COLUMNS)
                    .where(workspaces.c.id == ctx.workspace_id)
                    # NO KEY UPDATE, as every other Workspace lock (engine/fairness.py).
                    .with_for_update(key_share=True)
                )
            ).one_or_none()
            if row is None:
                raise ProblemError(404, "not_found", "Workspace not found")

            before: dict[str, Any] = {}
            after: dict[str, Any] = {}
            values: dict[str, Any] = {}
            if body.name is not None:
                before["name"] = row.name
                after["name"] = body.name
                values["name"] = body.name
            if body.settings is not None and ERROR_WORKFLOW_KEY in body.settings.model_fields_set:
                new_error = body.settings.error_workflow_id
                if new_error != row.error_workflow_id:
                    if new_error is not None:
                        await _check_error_workflow(conn, new_error)
                    key = f"settings.{ERROR_WORKFLOW_KEY}"
                    before[key] = (
                        None if row.error_workflow_id is None else str(row.error_workflow_id)
                    )
                    after[key] = None if new_error is None else str(new_error)
                    values["error_workflow_id"] = new_error
            json_settings = {k: v for k, v in patch_settings.items() if k != ERROR_WORKFLOW_KEY}
            for key, new_value in json_settings.items():
                before[f"settings.{key}"] = row.settings.get(key)
                after[f"settings.{key}"] = new_value
            if json_settings:
                values["settings"] = {**row.settings, **json_settings}

            diff = diff_summary(before, after)
            if not diff:
                return _workspace_body(row)

            # The audit row goes first, in the same transaction: a rejected change rolls it back.
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=ctx.api_key_id,
                action="workspace.settings_changed",
                target_type="workspace",
                target_id=str(ctx.workspace_id),
                diff=diff,
            )
            updated = (
                await conn.execute(
                    update(workspaces)
                    .where(workspaces.c.id == ctx.workspace_id)
                    .values(**values)
                    .returning(*_COLUMNS)
                )
            ).one()
    except IntegrityError as exc:
        if NAME_LENGTH_CONSTRAINT not in str(exc.orig):
            raise
        raise ProblemError(
            422,
            "name_too_long",
            "Workspace name must be between 1 and 100 characters",
        ) from exc
    return _workspace_body(updated)
