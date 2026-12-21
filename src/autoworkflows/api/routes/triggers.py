"""Trigger management (ticket 34): create, list, edit, delete and rotate webhook Triggers.

Every change is audited in the same
transaction, and no audit diff holds a webhook token. A token is shown in `url`, and only there.

Cron Triggers (ticket 36) take `{expression, timezone}`. Their `next_fire_at` is computed from the
database clock on create and on every config change, and is shown in the body.
"""

import uuid
from typing import Any, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ValidationError
from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.context import EditorContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.audit import diff_summary, write_audit
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, credentials, triggers, workflows
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.triggers.cron import (
    STORED_CONFIG_MIN_INTERVAL_S,
    CronConfig,
    CronConfigError,
    first_fire_after,
    parse_cron_config,
)
from autoworkflows.triggers.poll import (
    MIN_POLL_INTERVAL_S,
    AnyPollConfig,
    ImapPollConfig,
    PollConfig,
    PollConfigError,
    check_expressions,
    parse_poll_config,
)
from autoworkflows.triggers.webhook import WebhookConfig, new_webhook_token

router = APIRouter(tags=["triggers"])
_REQUEST_CREDENTIAL_KINDS = frozenset(
    {"bearer", "header", "basic", "query", "google_service_account"}
)

_COLUMNS = (
    triggers.c.id,
    triggers.c.workflow_id,
    triggers.c.kind,
    triggers.c.config,
    triggers.c.webhook_token,
    triggers.c.next_fire_at,
    triggers.c.created_at,
    triggers.c.updated_at,
    triggers.c.consecutive_failures,
    triggers.c.disabled_at,
    triggers.c.disabled_reason,
)


class TriggerCreate(BaseModel):
    kind: Literal["webhook", "cron", "poll"]
    config: dict[str, Any] = {}


class TriggerPatch(BaseModel):
    config: dict[str, Any]


def _webhook_url(request: Request, token: str) -> str:
    base: str = request.app.state.settings.public_base_url.rstrip("/")
    return f"{base}/hooks/{token}"


def _trigger_body(request: Request, row: Any) -> dict[str, Any]:
    """The public shape. The token leaves only as part of `url`. Only a webhook Trigger has a
    URL. `next_fire_at` is set for a cron Trigger and null otherwise."""
    token = row["webhook_token"]
    return {
        "id": row["id"],
        "workflow_id": row["workflow_id"],
        "kind": row["kind"],
        "config": row["config"],
        "url": _webhook_url(request, token) if token is not None else None,
        "next_fire_at": row["next_fire_at"],
        # A polling Trigger's failure count, and why it is disabled (null while it is enabled).
        "consecutive_failures": row["consecutive_failures"],
        "disabled_reason": row["disabled_reason"],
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


def _min_interval(request: Request, floor: int) -> int:
    """The shortest interval a Trigger may be saved with: the Trigger kind's own floor, raised to
    QUOTA_MIN_TRIGGER_INTERVAL_S when that is set (ADR-0018)."""
    quota = request.app.state.settings.quota_min_trigger_interval_s
    return floor if quota is None else max(floor, quota)


def _validate_cron_config(
    request: Request, config: dict[str, Any]
) -> tuple[dict[str, Any], CronConfig, ZoneInfo]:
    """A cron config, normalised, with its parsed form and zone. A refusal is 422, with the domain
    code (cron_invalid, timezone_invalid, cron_interval_too_short) in errors[].code."""
    try:
        parsed, zone = parse_cron_config(
            config, min_interval_s=_min_interval(request, STORED_CONFIG_MIN_INTERVAL_S)
        )
    except CronConfigError as exc:
        raise ProblemError(
            422,
            "invalid_trigger_config",
            "The trigger config is invalid",
            errors=[{"path": exc.path, "code": exc.code, "message": exc.message}],
        ) from exc
    stored = {"expression": parsed.expression, "timezone": parsed.timezone}
    return stored, parsed, zone


def _validate_poll_config(request: Request, config: dict[str, Any]) -> AnyPollConfig:
    """A poll config, parsed for its source, and an HTTP source's Expressions checked. A refusal is
    422, with the domain code (poll_invalid, poll_interval_too_short, expression_invalid) in
    errors[].code."""
    try:
        parsed = parse_poll_config(
            config, min_interval_s=_min_interval(request, MIN_POLL_INTERVAL_S)
        )
        if isinstance(parsed, PollConfig):
            check_expressions(parsed, request.app.state.expressions)
    except PollConfigError as exc:
        raise ProblemError(
            422,
            "invalid_trigger_config",
            "The trigger config is invalid",
            errors=[{"path": exc.path, "code": exc.code, "message": exc.message}],
        ) from exc
    return parsed


async def _check_poll_credential(
    conn: AsyncConnection, workspace_id: uuid.UUID, config: AnyPollConfig
) -> None:
    """A poll source's credential must be one of this Workspace's, of a kind the source uses: a
    request credential for HTTP (bearer, header, basic or query), an `imap` one for IMAP."""
    if isinstance(config, ImapPollConfig):
        path, credential_id = "config/credential_id", config.credential_id
        allowed = frozenset({"imap"})
        wrong_kind = "The IMAP credential must be an imap kind"
    else:
        path, credential_id = "config/request/credential_id", config.request.credential_id
        if credential_id is None:
            return
        allowed = _REQUEST_CREDENTIAL_KINDS
        wrong_kind = "The request credential must be a bearer, header, basic or query kind"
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
    elif kind not in allowed:
        code, message = "credential_kind_invalid", wrong_kind
    else:
        return
    raise ProblemError(
        422,
        "invalid_trigger_config",
        "The trigger config is invalid",
        errors=[{"path": path, "code": code, "message": message}],
    )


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


async def _app_now(conn: AsyncConnection) -> Any:
    """The database clock (ADR-0008): the instant every cron calculation starts from."""
    return (await conn.execute(text("SELECT app_now()"))).scalar_one()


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
    cron_parts: tuple[CronConfig, ZoneInfo] | None = None
    poll_config: AnyPollConfig | None = None
    if body.kind == "cron":
        config, parsed, zone = _validate_cron_config(request, body.config)
        cron_parts = (parsed, zone)
        token = None
    elif body.kind == "poll":
        poll_config = _validate_poll_config(request, body.config)
        config = poll_config.to_json()
        token = None
    else:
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
        next_fire_at = None
        if cron_parts is not None:
            parsed, zone = cron_parts
            next_fire_at = first_fire_after(parsed, zone, await _app_now(conn))
        elif poll_config is not None:
            # The first poll is due now: it is the Baseline (ticket 54).
            await _check_poll_credential(conn, ctx.workspace_id, poll_config)
            next_fire_at = await _app_now(conn)
        else:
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
                        kind=body.kind,
                        config=config,
                        webhook_token=token,
                        next_fire_at=next_fire_at,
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
            actor=ctx.actor,
            action="trigger.created",
            target_type="trigger",
            target_id=str(trigger_id),
            diff=diff_summary({}, {"kind": body.kind, "config": config}),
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
    bodies = [_trigger_body(request, row) for row in rows]
    return page(bodies, limit, lambda body: body["id"])


@router.patch("/triggers/{trigger_id}")
async def update_trigger(
    trigger_id: uuid.UUID,
    body: TriggerPatch,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = await _lock_trigger(conn, trigger_id)
        next_fire_at = None
        # A poll Trigger starts a new Baseline when what it fetches changes, and saving a disabled
        # one re-enables it (ticket 54). Both poll again from now, recording before any Run starts.
        rebaseline = False
        if row["kind"] == "cron":
            # Editing the expression or the timezone recomputes the next fire from now.
            config, parsed, zone = _validate_cron_config(request, body.config)
            if config != row["config"]:
                next_fire_at = first_fire_after(parsed, zone, await _app_now(conn))
        elif row["kind"] == "poll":
            poll_config = _validate_poll_config(request, body.config)
            await _check_poll_credential(conn, ctx.workspace_id, poll_config)
            config = poll_config.to_json()
            previous = parse_poll_config(row["config"], min_interval_s=STORED_CONFIG_MIN_INTERVAL_S)
            rebaseline = (
                row["disabled_at"] is not None
                or previous.fetch_identity() != poll_config.fetch_identity()
            )
            if rebaseline:
                next_fire_at = await _app_now(conn)
        else:
            config = _validate_config(body.config)
            await _check_signing_credential(conn, ctx.workspace_id, config)
        changes = diff_summary({"config": row["config"]}, {"config": config})
        if changes or rebaseline:
            values: dict[str, Any] = {"config": config, "updated_at": APP_NOW}
            if row["kind"] == "cron":
                # A changed config is a cron config that differs, so next_fire_at was computed.
                values["next_fire_at"] = next_fire_at
            if rebaseline:
                values.update(
                    next_fire_at=next_fire_at,
                    baseline_done=False,
                    poll_generation=triggers.c.poll_generation + 1,
                    consecutive_failures=0,
                    disabled_at=None,
                    disabled_reason=None,
                    poll_state=None,
                )
            row = (
                (
                    await conn.execute(
                        update(triggers)
                        .where(triggers.c.id == trigger_id)
                        .values(**values)
                        .returning(*_COLUMNS)
                    )
                )
                .mappings()
                .one()
            )
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor=ctx.actor,
                action="trigger.updated",
                target_type="trigger",
                target_id=str(trigger_id),
                # Empty only when a disabled poll Trigger is saved unchanged: it was re-enabled.
                diff=changes or {"enabled": {"from": False, "to": True}},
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
            actor=ctx.actor,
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
        locked = await _lock_trigger(conn, trigger_id)
        if locked["kind"] != "webhook":
            raise ProblemError(409, "not_a_webhook", "Only a webhook Trigger has a URL to rotate")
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
            actor=ctx.actor,
            action="trigger.token_rotated",
            target_type="trigger",
            target_id=str(trigger_id),
            diff={"webhook_token": "rotated"},
        )
    return _trigger_body(request, row)
