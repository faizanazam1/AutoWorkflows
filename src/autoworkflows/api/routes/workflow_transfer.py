"""Workflow export, import and duplicate (spec "Workflow management").

Export is a versioned JSON document with the Draft only. It never carries a Credential, a Trigger
or a Trigger token, and no id of this database: a Credential or Body Workflow that a Node uses is
written as a reference by name (`{"$credential": {"name", "kind"}}`, `{"$workflow": {"name"}}`),
and the Workflow's own id is left out.

Import creates a new Workflow from such a document. It refuses an unknown `format_version`, and a
document whose named Credential or Body Workflow does not exist here, with a list of the
problems to fix (422 `import_unresolved`, one error per reference). Nothing is created then.

Duplicate copies the Draft (and the Workflow's settings) into a new Workflow with a new name. The
copy is not published or enabled and has no Triggers.
"""

import copy
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.context import RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.problems import ProblemError
from autoworkflows.api.quotas import ensure_workflow_room
from autoworkflows.api.routes.workflows import _COLUMNS, _store_draft
from autoworkflows.infra.audit import write_audit
from autoworkflows.infra.expressions import ExpressionError, Expressions
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import credentials, workflows
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import NodeRegistry

router = APIRouter(tags=["workflows"])

FORMAT = "autoworkflows.workflow"
FORMAT_VERSION = 1
SUPPORTED_FORMAT_VERSIONS = (FORMAT_VERSION,)
NAME_MAX = 100
CREDENTIAL_REF = "$credential"
WORKFLOW_REF = "$workflow"
_SETTINGS = ("max_concurrent_runs", "on_limit", "run_timeout_s")


class ExportedSettings(BaseModel):
    max_concurrent_runs: int | None
    on_limit: Literal["queue", "drop"]
    run_timeout_s: int


class WorkflowExport(BaseModel):
    format: Literal["autoworkflows.workflow"]
    format_version: int
    name: str
    draft: Any
    output_expression: str | None
    settings: ExportedSettings


class DuplicateBody(BaseModel):
    # Defaults to "<name> (copy)".
    name: Annotated[str | None, Field(min_length=1, max_length=NAME_MAX)] = None


# ---- pointers into a Node's config ----------------------------------------------------------


def _split(pointer: str) -> list[str]:
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")[1:]]


def _get(config: Any, parts: list[str]) -> Any:
    for part in parts:
        if not isinstance(config, dict) or part not in config:
            return None
        config = config[part]
    return config


def _set(config: Any, parts: list[str], value: Any) -> None:
    for part in parts[:-1]:
        config = config[part]
    config[parts[-1]] = value


def _node_refs(registry: NodeRegistry, node: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """The (reference kind, config path) pairs of one Node: credential ids and Body Workflow ids."""
    node_type, version = node.get("type"), node.get("type_version")
    if not isinstance(node_type, str) or not isinstance(version, int):
        return []
    node_cls = registry.get(node_type, version)
    if node_cls is None or not isinstance(node.get("config"), dict):
        return []
    refs = [(CREDENTIAL_REF, _split(p)) for p in node_cls.credential_fields]
    refs += [(WORKFLOW_REF, _split(p)) for p in node_cls.body_workflow_fields]
    return refs


def _nodes(draft: Any) -> list[dict[str, Any]]:
    raw = draft.get("nodes") if isinstance(draft, dict) else None
    return [node for node in raw if isinstance(node, dict)] if isinstance(raw, list) else []


def _as_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


# ---- export ---------------------------------------------------------------------------------


async def _names_for_export(
    conn: AsyncConnection, ids: set[uuid.UUID], *, table: Any, extra: list[Any]
) -> dict[uuid.UUID, Any]:
    if not ids:
        return {}
    rows = await conn.execute(select(table.c.id, table.c.name, *extra).where(table.c.id.in_(ids)))
    return {row.id: row for row in rows}


async def _exportable_draft(conn: AsyncConnection, registry: NodeRegistry, draft: Any) -> Any:
    """A copy of the Draft with every Credential and Body Workflow id replaced by its name."""
    exported = copy.deepcopy(draft)
    found: list[tuple[dict[str, Any], str, list[str], uuid.UUID | None]] = []
    credential_ids: set[uuid.UUID] = set()
    workflow_ids: set[uuid.UUID] = set()
    for node in _nodes(exported):
        for ref_kind, parts in _node_refs(registry, node):
            value = _get(node["config"], parts)
            if value is None:
                continue
            ref_id = _as_uuid(value)
            found.append((node, ref_kind, parts, ref_id))
            if ref_id is not None:
                (credential_ids if ref_kind == CREDENTIAL_REF else workflow_ids).add(ref_id)
    cred_rows = await _names_for_export(
        conn, credential_ids, table=credentials, extra=[credentials.c.kind]
    )
    wf_rows = await _names_for_export(conn, workflow_ids, table=workflows, extra=[])
    for node, ref_kind, parts, ref_id in found:
        if ref_kind == CREDENTIAL_REF:
            row = cred_rows.get(ref_id) if ref_id else None
            ref: dict[str, Any] = {
                "name": None if row is None else row.name,
                "kind": None if row is None else row.kind,
            }
        else:
            row = wf_rows.get(ref_id) if ref_id else None
            ref = {"name": None if row is None else row.name}
        _set(node["config"], parts, {ref_kind: ref})
    return exported


@router.get("/workflows/{workflow_id}/export", response_model=WorkflowExport)
async def export_workflow(
    workflow_id: uuid.UUID, request: Request, ctx: RequestContextDep, engine: EngineDep
) -> dict[str, Any]:
    registry: NodeRegistry = request.app.state.node_registry
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (
            (await conn.execute(select(*_COLUMNS).where(workflows.c.id == workflow_id)))
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ProblemError(404, "not_found", "Workflow not found")
        draft = await _exportable_draft(conn, registry, row["draft"])
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "name": row["name"],
        "draft": draft,
        "output_expression": row["output_expression"],
        "settings": {name: row[name] for name in _SETTINGS},
    }


# ---- import ---------------------------------------------------------------------------------


def _bad_document(message: str, path: str = "") -> ProblemError:
    return ProblemError(
        422,
        "import_invalid",
        "This is not an AutoWorkflows workflow file",
        errors=[{"path": path, "code": "import_invalid", "message": message}],
    )


def _check_document(document: dict[str, Any]) -> None:
    if document.get("format") != FORMAT:
        raise _bad_document(f'The "format" member must be "{FORMAT}"', "/format")
    version = document.get("format_version")
    if isinstance(version, bool) or not isinstance(version, int):
        raise _bad_document('The "format_version" member must be a whole number', "/format_version")
    if version not in SUPPORTED_FORMAT_VERSIONS:
        raise ProblemError(
            422,
            "unsupported_format_version",
            "This workflow file was made by a different version of AutoWorkflows",
            f"The file has format version {version}. This app reads version "
            f"{', '.join(str(v) for v in SUPPORTED_FORMAT_VERSIONS)}.",
            supported_versions=list(SUPPORTED_FORMAT_VERSIONS),
        )
    name = document.get("name")
    if not isinstance(name, str) or not name.strip():
        raise _bad_document('The "name" member must be a non-empty string', "/name")
    if not isinstance(document.get("draft"), dict):
        raise _bad_document('The "draft" member must be a JSON object', "/draft")


def _ref_of(value: Any, ref_kind: str) -> dict[str, Any] | None:
    if isinstance(value, dict) and set(value) == {ref_kind} and isinstance(value[ref_kind], dict):
        return value[ref_kind]
    return None


async def _resolve_references(
    conn: AsyncConnection, registry: NodeRegistry, draft: dict[str, Any]
) -> list[dict[str, str]]:
    """Replace each named reference in `draft` (in place) by the id of the matching Credential or
    Workflow here. Returns one problem per reference that has none."""
    problems: list[dict[str, str]] = []
    for index, node in enumerate(_nodes(draft)):
        node_key = str(node.get("key", ""))
        for ref_kind, parts in _node_refs(registry, node):
            value = _get(node["config"], parts)
            if value is None:
                continue
            path = f"/nodes/{index}/config/" + "/".join(parts)
            ref = _ref_of(value, ref_kind)
            if ref is None:
                # Not a named reference: a raw id from a hand-made file would tie the document to
                # another database, so it is a problem too.
                problems.append(
                    {
                        "path": path,
                        "code": "reference_invalid",
                        "message": "Expected a reference by name, not an id",
                        "node_key": node_key,
                    }
                )
                continue
            name = ref.get("name")
            if ref_kind == CREDENTIAL_REF:
                found = (
                    None
                    if not isinstance(name, str)
                    else (
                        await conn.execute(
                            select(credentials.c.id, credentials.c.kind).where(
                                credentials.c.name == name
                            )
                        )
                    ).one_or_none()
                )
                if found is None:
                    problems.append(
                        {
                            "path": path,
                            "code": "credential_missing",
                            "message": f"Create a Credential named {name!r} first"
                            if isinstance(name, str)
                            else "The Node used a Credential that no longer existed when exported",
                            "node_key": node_key,
                        }
                    )
                elif ref.get("kind") is not None and ref.get("kind") != found.kind:
                    problems.append(
                        {
                            "path": path,
                            "code": "credential_kind_mismatch",
                            "message": f"The Credential {name!r} here is a {found.kind} "
                            f"Credential, the file needs a {ref.get('kind')} one",
                            "node_key": node_key,
                        }
                    )
                else:
                    _set(node["config"], parts, str(found.id))
            else:
                found_wf = (
                    None
                    if not isinstance(name, str)
                    else (
                        await conn.execute(
                            select(workflows.c.id)
                            .where(workflows.c.name == name, workflows.c.archived_at.is_(None))
                            .order_by(workflows.c.id.desc())
                            .limit(1)
                        )
                    ).one_or_none()
                )
                if found_wf is None:
                    problems.append(
                        {
                            "path": path,
                            "code": "body_workflow_missing",
                            "message": f"Create or import a Workflow named {name!r} first"
                            if isinstance(name, str)
                            else "The Node called a Workflow that no longer existed when exported",
                            "node_key": node_key,
                        }
                    )
                else:
                    _set(node["config"], parts, str(found_wf.id))
    return problems


async def _insert_workflow(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    actor: str,
    name: str,
    draft: Any,
    output_expression: str | None,
    settings: dict[str, Any],
    action: str,
    source: str,
) -> dict[str, Any]:
    row = (
        (
            await conn.execute(
                insert(workflows)
                .values(
                    id=new_id(),
                    workspace_id=workspace_id,
                    name=name,
                    draft=draft,
                    output_expression=output_expression,
                    **settings,
                )
                .returning(*_COLUMNS)
            )
        )
        .mappings()
        .one()
    )
    await write_audit(
        conn,
        workspace_id=workspace_id,
        actor=actor,
        action=action,
        target_type="workflow",
        target_id=str(row["id"]),
        diff={"source": source},
    )
    return dict(row)


def _clean_settings(raw: Any) -> dict[str, Any]:
    """The Workflow settings of a document that have a valid shape. Anything else is dropped, so
    a hand-edited file falls back to the defaults instead of failing."""
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, Any] = {}
    cap = raw.get("max_concurrent_runs")
    valid_cap = cap is None or (isinstance(cap, int) and not isinstance(cap, bool) and cap > 0)
    if "max_concurrent_runs" in raw and valid_cap:
        cleaned["max_concurrent_runs"] = cap
    if raw.get("on_limit") in ("queue", "drop"):
        cleaned["on_limit"] = raw["on_limit"]
    timeout = raw.get("run_timeout_s")
    if isinstance(timeout, int) and not isinstance(timeout, bool) and timeout > 0:
        cleaned["run_timeout_s"] = timeout
    return cleaned


@router.post("/workflows/import", status_code=201)
async def import_workflow(
    document: dict[str, Any], request: Request, ctx: RequestContextDep, engine: EngineDep
) -> dict[str, Any]:
    """Create a Workflow from an exported document. The body is the document itself."""
    _check_document(document)
    registry: NodeRegistry = request.app.state.node_registry
    draft = copy.deepcopy(document["draft"])
    output_expression = document.get("output_expression")
    if output_expression is not None:
        expressions: Expressions = request.app.state.expressions
        try:
            if not isinstance(output_expression, str):
                raise _bad_document(
                    'The "output_expression" member must be text or null', "/output_expression"
                )
            expressions.parse(output_expression)
        except ExpressionError as exc:
            raise _bad_document(exc.message, "/output_expression") from exc
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        problems = await _resolve_references(conn, registry, draft)
        if problems:
            raise ProblemError(
                422,
                "import_unresolved",
                "This workflow needs things that do not exist here yet",
                "Fix each problem, then import the file again.",
                errors=problems,
            )
        draft_issues = _store_draft(request, draft)
        await ensure_workflow_room(conn, request, ctx.workspace_id)
        row = await _insert_workflow(
            conn,
            workspace_id=ctx.workspace_id,
            actor=ctx.actor,
            name=document["name"].strip()[:NAME_MAX],
            draft=draft,
            output_expression=output_expression,
            settings=_clean_settings(document.get("settings")),
            action="workflow.imported",
            source="import",
        )
    return {**row, "draft_issues": draft_issues}


# ---- duplicate ------------------------------------------------------------------------------


@router.post("/workflows/{workflow_id}/duplicate", status_code=201)
async def duplicate_workflow(
    workflow_id: uuid.UUID,
    request: Request,
    ctx: RequestContextDep,
    engine: EngineDep,
    body: DuplicateBody | None = None,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        source = (
            (await conn.execute(select(*_COLUMNS).where(workflows.c.id == workflow_id)))
            .mappings()
            .one_or_none()
        )
        if source is None:
            raise ProblemError(404, "not_found", "Workflow not found")
        name = (body.name if body and body.name else f"{source['name'][: NAME_MAX - 7]} (copy)")[
            :NAME_MAX
        ]
        draft_issues = _store_draft(request, source["draft"])
        await ensure_workflow_room(conn, request, ctx.workspace_id)
        row = await _insert_workflow(
            conn,
            workspace_id=ctx.workspace_id,
            actor=ctx.actor,
            name=name,
            draft=source["draft"],
            output_expression=source["output_expression"],
            settings={key: source[key] for key in _SETTINGS},
            action="workflow.duplicated",
            source=str(workflow_id),
        )
    return {**row, "draft_issues": draft_issues}
