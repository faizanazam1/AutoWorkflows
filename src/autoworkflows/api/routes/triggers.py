"""Trigger management (ticket 34): create, list, edit, delete and rotate webhook Triggers.

Editors and owners change Triggers. Any role reads them. Every change is audited in the same
transaction, and no audit diff holds a webhook token. A token is shown in `url`, and only there.
"""

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.context import EditorContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.audit import diff_summary, write_audit
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, credentials, triggers, workflows
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.triggers.webhook import WebhookConfig, new_webhook_token

router = APIRouter(tags=["triggers"])

_COLUMNS = (
    triggers.c.id,
    triggers.c.workflow_id,
    triggers.c.kind,
    triggers.c.config,
    triggers.c.webhook_token,
    triggers.c.created_at,
    triggers.c.updated_at,
)


class TriggerCreate(BaseModel):
    kind: Literal["webhook", "cron", "poll"]
    config: dict[str, Any] = {}


class TriggerPatch(BaseModel):
    config: dict[str, Any]


def _webhook_url(request: Request, token: str) -> str:
    base: str = request.app.state.settings.public_base_url.rstrip("/")
    return f"{base}/hooks/{token}"


def _trigger_body(request: Request, row: Any, *, show_url: bool = True) -> dict[str, Any]:
    """The public shape. The token leaves only as part of `url`, and only for editors and owners:
    the URL is a capability that starts Runs, so a viewer must not be able to use it."""
    return {
        "id": row["id"],
        "workflow_id": row["workflow_id"],
        "kind": row["kind"],
        "config": row["config"],
        "url": _webhook_url(request, row["webhook_token"]) if show_url else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _validate_config(config: dict[str, Any]) -> dict[str, Any]:
    try:
        # mode="json" so the stored config holds only JSON types (the HMAC credential id is a UUID).
        return WebhookConfig.model_validate(config).model_dump(mode="json")
    except ValidationError as exc:
        errors = [
            {
                "path": "config/" + "/".join(str(p) for p in err["loc"]),
                "code": str(err["type"]),
                "message": str(err["msg"]),
            }
            for err in exc.errors()
        ]
        raise ProblemError(
            422, "invalid_trigger_config", "The trigger config is invalid", errors=errors
        ) from exc


async def _check_signing_credential(
    conn: AsyncConnection, workspace_id: uuid.UUID, config: dict[str, Any]
) -> None:
    """An HMAC Trigger must name a bearer credential of this Workspace: its token is the secret.
    Checked on save, so a Trigger cannot be saved that could never verify a delivery."""
    hmac_config = config.get("hmac")
    if hmac_config is None:
        return
    credential_id = uuid.UUID(hmac_config["credential_id"])
    kind = (
        await conn.execute(
            select(credentials.c.kind).where(
                credentials.c.id == credential_id,
                credentials.c.workspace_id == workspace_id,
            )
        )
    ).scalar_one_or_none()
    if kind is None:
        code, message = "credential_not_found", "No credential with this id is in the workspace"
    elif kind != "bearer":
        code, message = "credential_kind_invalid", "The signing credential must be a bearer kind"
    else:
        return
    raise ProblemError(
        422,
        "invalid_trigger_config",
        "The trigger config is invalid",
        errors=[{"path": "config/hmac/credential_id", "code": code, "message": message}],
    )


async def _lock_trigger(conn: AsyncConnection, trigger_id: uuid.UUID) -> Any:
    row = (
        (await conn.execute(select(*_COLUMNS).where(triggers.c.id == trigger_id).with_for_update()))
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ProblemError(404, "not_found", "Trigger not found")
    return row


@router.post("/workflows/{workflow_id}/triggers", status_code=201)
async def create_trigger(
    workflow_id: uuid.UUID,
    body: TriggerCreate,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    if body.kind != "webhook":
        raise ProblemError(
            422, "unsupported_trigger_kind", f"Trigger kind '{body.kind}' is not available yet"
        )
    config = _validate_config(body.config)
    token = new_webhook_token()
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        wf = (
            (
                await conn.execute(
                    select(workflows.c.archived_at)
                    .where(workflows.c.id == workflow_id)
                    .with_for_update(read=True)
                )
            )
            .mappings()
            .one_or_none()
        )
        if wf is None:
            raise ProblemError(404, "not_found", "Workflow not found")
        if wf["archived_at"] is not None:
            raise ProblemError(409, "workflow_archived", "The workflow is archived")
        await _check_signing_credential(conn, ctx.workspace_id, config)
        trigger_id = new_id()
        row = (
            (
                await conn.execute(
                    insert(triggers)
                    .values(
                        id=trigger_id,
                        workspace_id=ctx.workspace_id,
                        workflow_id=workflow_id,
                        kind="webhook",
                        config=config,
                        webhook_token=token,
                    )
                    .returning(*_COLUMNS)
                )
            )
            .mappings()
            .one()
        )
        await write_audit(
            conn,
            workspace_id=ctx.workspace_id,
            actor_user_id=ctx.user_id,
            actor_api_key_id=ctx.api_key_id,
            action="trigger.created",
            target_type="trigger",
            target_id=str(trigger_id),
            diff=diff_summary({}, {"kind": "webhook", "config": config}),
        )
    return _trigger_body(request, row)


@router.get("/workflows/{workflow_id}/triggers")
async def list_triggers(
    workflow_id: uuid.UUID,
    request: Request,
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    query = (
        select(*_COLUMNS)
        .where(triggers.c.workflow_id == workflow_id)
        .order_by(triggers.c.id.desc())
        .limit(limit + 1)
    )
    if cursor is not None:
        query = query.where(triggers.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        exists = (
            await conn.execute(select(workflows.c.id).where(workflows.c.id == workflow_id))
        ).one_or_none()
        if exists is None:
            raise ProblemError(404, "not_found", "Workflow not found")
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    bodies = [_trigger_body(request, row, show_url=ctx.can_edit) for row in rows]
    return page(bodies, limit, lambda body: body["id"])


@router.patch("/triggers/{trigger_id}")
async def update_trigger(
    trigger_id: uuid.UUID,
    body: TriggerPatch,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    config = _validate_config(body.config)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = await _lock_trigger(conn, trigger_id)
        await _check_signing_credential(conn, ctx.workspace_id, config)
        changes = diff_summary({"config": row["config"]}, {"config": config})
        if changes:
            row = (
                (
                    await conn.execute(
                        update(triggers)
                        .where(triggers.c.id == trigger_id)
                        .values(config=config, updated_at=APP_NOW)
                        .returning(*_COLUMNS)
                    )
                )
                .mappings()
                .one()
            )
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor_user_id=ctx.user_id,
                actor_api_key_id=ctx.api_key_id,
                action="trigger.updated",
                target_type="trigger",
                target_id=str(trigger_id),
                diff=changes,
            )
    return _trigger_body(request, row)


@router.delete("/triggers/{trigger_id}", status_code=204)
async def delete_trigger(
    trigger_id: uuid.UUID,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> Response:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = await _lock_trigger(conn, trigger_id)
        await conn.execute(triggers.delete().where(triggers.c.id == trigger_id))
        await write_audit(
            conn,
            workspace_id=ctx.workspace_id,
            actor_user_id=ctx.user_id,
            actor_api_key_id=ctx.api_key_id,
            action="trigger.deleted",
            target_type="trigger",
            target_id=str(trigger_id),
            diff=diff_summary({"config": row["config"]}, {}),
        )
    return Response(status_code=204)


@router.post("/triggers/{trigger_id}/rotate")
async def rotate_trigger_token(
    trigger_id: uuid.UUID,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    """Replace the webhook token. The old URL answers 404 as soon as this commits."""
    new_token = new_webhook_token()
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        await _lock_trigger(conn, trigger_id)
        row = (
            (
                await conn.execute(
                    update(triggers)
                    .where(triggers.c.id == trigger_id)
                    .values(webhook_token=new_token, updated_at=APP_NOW)
                    .returning(*_COLUMNS)
                )
            )
            .mappings()
            .one()
        )
        await write_audit(
            conn,
            workspace_id=ctx.workspace_id,
            actor_user_id=ctx.user_id,
            actor_api_key_id=ctx.api_key_id,
            action="trigger.token_rotated",
            target_type="trigger",
            target_id=str(trigger_id),
            diff={"webhook_token": "rotated"},
        )
    return _trigger_body(request, row)
