"""Credentials: write-only secrets that Workflows reference by id (spec "Secrets"; stories 83, 86).

Create, rename, rotate and delete. List and read give metadata only, so a Node can offer them
for picking. No response carries a secret value, and no audit diff
does.

The secret is validated (domain/credentials.py), encrypted with the current key of the keyring
(infra/crypto.py) under AAD workspace_id || credential_id, and stored. Deleting a credential that
a Workflow uses needs ?confirm=true; without it the conflict lists the Workflows that use it.
"""

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.context import EditorContextDep, OwnerContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError
from autoworkflows.api.quotas import ensure_credential_room
from autoworkflows.domain.credentials import SecretError, display_value, parse_secret
from autoworkflows.infra.audit import write_audit
from autoworkflows.infra.crypto import Keyring, credential_aad
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import (
    APP_NOW,
    credentials,
    triggers,
    workflow_versions,
    workflows,
)
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import NodeRegistry

router = APIRouter(tags=["credentials"])

Name = Annotated[str, Field(min_length=1, max_length=100)]

_METADATA = (
    credentials.c.id,
    credentials.c.name,
    credentials.c.kind,
    credentials.c.display_value,
    credentials.c.created_at,
    credentials.c.updated_at,
)
_NAME_KEY = "credentials_workspace_id_name_key"


class CredentialCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    # The kind is checked by parse_secret, against the error codes it returns.
    kind: str
    # Typed as Any on purpose: the shape depends on `kind`, and parse_secret checks it without
    # echoing the value. FastAPI's own 422 would repeat the input, so it must not see the secret.
    secret: Any


class CredentialUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    secret: Any = None


def _invalid(exc: SecretError) -> ProblemError:
    return ProblemError(
        422,
        "secret_invalid",
        "The credential is not valid",
        errors=[{"path": exc.path, "code": exc.code, "message": exc.message}],
    )


def _registry(request: Request) -> NodeRegistry:
    registry: NodeRegistry = request.app.state.node_registry
    return registry


def _keyring(request: Request) -> Keyring:
    keyring: Keyring = request.app.state.keyring
    return keyring


def _meta(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "display_value": row["display_value"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _encrypt(
    keyring: Keyring, workspace_id: uuid.UUID, credential_id: uuid.UUID, secret: Mapping[str, str]
) -> dict[str, Any]:
    """The stored columns for a secret, under the current key and a fresh nonce."""
    plaintext = json.dumps(dict(secret), sort_keys=True, separators=(",", ":")).encode()
    version, nonce, ciphertext = keyring.encrypt(
        plaintext, credential_aad(workspace_id, credential_id)
    )
    return {"key_version": version, "nonce": nonce, "ciphertext": ciphertext}


def _pointer_values(config: Any, pointer: str) -> list[Any]:
    """The value at a JSON pointer in a Node config, as a list (empty when the path is absent)."""
    current: Any = config
    for raw in pointer.split("/")[1:]:
        part = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return []
    return [current]


def _graph_references(graph: Any, registry: NodeRegistry, credential_id: uuid.UUID) -> bool:
    """Whether a graph JSON has a Node whose declared credential field names this credential."""
    if not isinstance(graph, dict):
        return False
    nodes = graph.get("nodes")
    if not isinstance(nodes, list):
        return False
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_type, version = node.get("type"), node.get("type_version")
        if not isinstance(node_type, str) or not isinstance(version, int):
            continue
        node_cls = registry.get(node_type, version)
        if node_cls is None:
            continue
        for pointer in node_cls.credential_fields:
            for value in _pointer_values(node.get("config"), pointer):
                try:
                    if uuid.UUID(str(value)) == credential_id:
                        return True
                except ValueError:
                    continue
    return False


async def _used_by(
    conn: AsyncConnection, registry: NodeRegistry, credential_id: uuid.UUID
) -> list[dict[str, str]]:
    """The non-archived Workflows whose Draft or active Version references the credential, or
    whose webhook Trigger signs with it."""
    rows = (
        await conn.execute(
            select(workflows.c.id, workflows.c.name, workflows.c.draft, workflow_versions.c.graph)
            .select_from(
                workflows.outerjoin(
                    workflow_versions,
                    workflow_versions.c.id == workflows.c.active_version_id,
                )
            )
            .where(workflows.c.archived_at.is_(None))
            .order_by(workflows.c.id)
        )
    ).all()
    # A webhook Trigger that verifies signatures with the credential is a use too (ticket 35).
    signing = set(
        (
            await conn.execute(
                select(triggers.c.workflow_id).where(
                    triggers.c.config["hmac"]["credential_id"].astext == str(credential_id)
                )
            )
        ).scalars()
    )
    return [
        {"workflow_id": str(row.id), "name": row.name}
        for row in rows
        if row.id in signing
        or _graph_references(row.draft, registry, credential_id)
        or _graph_references(row.graph, registry, credential_id)
    ]


async def _load(conn: AsyncConnection, credential_id: uuid.UUID, *, lock: bool = False) -> Any:
    query = select(*_METADATA).where(credentials.c.id == credential_id)
    if lock:
        query = query.with_for_update()
    row = (await conn.execute(query)).one_or_none()
    if row is None:
        raise ProblemError(404, "not_found", "Credential not found")
    return row


@router.post("/credentials", status_code=201)
async def create_credential(
    body: CredentialCreate,
    request: Request,
    ctx: OwnerContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    try:
        secret = parse_secret(body.kind, body.secret)
    except SecretError as exc:
        raise _invalid(exc) from None
    shown = display_value(body.kind, secret)
    credential_id = new_id()
    stored = _encrypt(_keyring(request), ctx.workspace_id, credential_id, secret)
    try:
        async with tenant_transaction(engine, ctx.workspace_id) as conn:
            await ensure_credential_room(conn, request, ctx.workspace_id)
            row = (
                await conn.execute(
                    insert(credentials)
                    .values(
                        id=credential_id,
                        workspace_id=ctx.workspace_id,
                        name=body.name,
                        kind=body.kind,
                        display_value=shown,
                        **stored,
                    )
                    .returning(*_METADATA)
                )
            ).one()
            await write_audit(
                conn,
                workspace_id=ctx.workspace_id,
                actor=ctx.actor,
                action="credential.created",
                target_type="credential",
                target_id=str(credential_id),
                diff={"name": body.name, "kind": body.kind},
            )
    except IntegrityError as exc:
        if _NAME_KEY not in str(exc.orig):
            raise
        raise ProblemError(
            409, "name_taken", "A credential with this name already exists"
        ) from None
    return _meta(row._mapping)


@router.get("/credentials")
async def list_credentials(
    ctx: EditorContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    query = select(*_METADATA).order_by(credentials.c.id.desc()).limit(limit + 1)
    if cursor is not None:
        query = query.where(credentials.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows: Sequence[Mapping[str, Any]] = [
            _meta(row._mapping) for row in (await conn.execute(query)).all()
        ]
    return page(list(rows), limit, lambda row: row["id"])


@router.get("/credentials/{credential_id}")
async def get_credential(
    credential_id: uuid.UUID,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = await _load(conn, credential_id)
        used_by = await _used_by(conn, _registry(request), credential_id)
    return {**_meta(row._mapping), "used_by": used_by}


@router.put("/credentials/{credential_id}")
async def update_credential(
    credential_id: uuid.UUID,
    body: CredentialUpdate,
    request: Request,
    ctx: OwnerContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    try:
        async with tenant_transaction(engine, ctx.workspace_id) as conn:
            current = (await _load(conn, credential_id, lock=True))._mapping
            values: dict[str, Any] = {}
            diff: dict[str, Any] = {}
            if body.name is not None and body.name != current["name"]:
                values["name"] = body.name
                diff["name"] = {"from": current["name"], "to": body.name}
            if body.secret is not None:
                try:
                    secret = parse_secret(current["kind"], body.secret)
                except SecretError as exc:
                    raise _invalid(exc) from None
                values.update(_encrypt(_keyring(request), ctx.workspace_id, credential_id, secret))
                values["display_value"] = display_value(current["kind"], secret)
                # Only the fact of the rotation is recorded, never the value.
                diff["secret"] = "rotated"
            if values:
                values["updated_at"] = APP_NOW
                await conn.execute(
                    update(credentials).where(credentials.c.id == credential_id).values(**values)
                )
                await write_audit(
                    conn,
                    workspace_id=ctx.workspace_id,
                    actor=ctx.actor,
                    action="credential.updated",
                    target_type="credential",
                    target_id=str(credential_id),
                    diff=diff,
                )
            row = await _load(conn, credential_id)
    except IntegrityError as exc:
        if _NAME_KEY not in str(exc.orig):
            raise
        raise ProblemError(
            409, "name_taken", "A credential with this name already exists"
        ) from None
    return _meta(row._mapping)


@router.delete("/credentials/{credential_id}", status_code=204)
async def delete_credential(
    credential_id: uuid.UUID,
    request: Request,
    ctx: OwnerContextDep,
    engine: EngineDep,
    confirm: Annotated[bool, Query()] = False,
) -> Response:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (await _load(conn, credential_id, lock=True))._mapping
        used_by = await _used_by(conn, _registry(request), credential_id)
        if used_by and not confirm:
            raise ProblemError(
                409,
                "credential_in_use",
                "This credential is used by Workflows. Pass confirm=true to delete it anyway.",
                used_by=used_by,
            )
        await conn.execute(delete(credentials).where(credentials.c.id == credential_id))
        await write_audit(
            conn,
            workspace_id=ctx.workspace_id,
            actor=ctx.actor,
            action="credential.deleted",
            target_type="credential",
            target_id=str(credential_id),
            diff={"name": row["name"], "kind": row["kind"]},
        )
    return Response(status_code=204)
