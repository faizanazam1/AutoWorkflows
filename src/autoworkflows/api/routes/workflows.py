"""Workflow CRUD and Draft validation (spec: "Versions, Admission and Workflow settings").

A Workflow's Draft is graph JSON, and it is autosaved while the author is still editing, so a
save stores any draft that is a JSON object, even one that fails validation (spec story 15: the
author never loses work). Its validation errors are returned with the Workflow as `draft_issues`,
the full list from validate_graph, or [] when the draft is valid. GET, POST and PATCH return it.
The list endpoint does not: it would validate every Draft on the page, so it leaves the field out.

Two limits still refuse a save with 422 `graph_invalid`, because they protect storage: a Draft
over the size limit (rule 9, `graph_too_large`) and a Draft over the Workspace's node quota
(`node_quota`). A Draft that is not a JSON object is refused too.

Publishing refuses any validation error (`_validate_draft`, used by workflow_versions.py), and so
does Run creation. A Workflow with an invalid Draft can be saved and reloaded, but not published.
"""

import json
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select, update

from autoworkflows.api.context import EditorContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError, quota_problem
from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import validate_graph
from autoworkflows.infra.expression_references import JsonataReferences
from autoworkflows.infra.expressions import ExpressionError, Expressions
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, workflows, workspaces
from autoworkflows.infra.settings import Settings
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import NodeRegistry, RegistryCatalog
from autoworkflows.runs.admission import admit_queued
from autoworkflows.runs.quotas import QuotaExceeded

router = APIRouter(tags=["workflows"])

Name = Annotated[str, Field(min_length=1, max_length=100)]
PositiveInt = Annotated[int, Field(gt=0)]
# The upper bound is the `max_run_timeout_s` quota, which comes from settings, so update_workflow
# checks it (_check_run_timeout) and not this model.
RunTimeoutSeconds = Annotated[int, Field(ge=1)]
OnLimit = Literal["queue", "drop"]

# Fields that may be omitted but not set to null. max_concurrent_runs is nullable on purpose:
# null means unlimited.
_NOT_NULL_ON_PATCH = ("name", "draft", "on_limit", "run_timeout_s")

_COLUMNS = (
    workflows.c.id,
    workflows.c.name,
    workflows.c.draft,
    workflows.c.enabled,
    workflows.c.archived_at,
    workflows.c.active_version_id,
    workflows.c.max_concurrent_runs,
    workflows.c.on_limit,
    workflows.c.run_timeout_s,
    workflows.c.output_expression,
    workflows.c.created_at,
    workflows.c.updated_at,
)


_PATCHABLE_COLUMNS = {
    "name": "name",
    "draft": "draft",
    "max_concurrent_runs": "max_concurrent_runs",
    "on_limit": "on_limit",
    "run_timeout_s": "run_timeout_s",
    "output_expression": "output_expression",
}


class WorkflowCreate(BaseModel):
    name: Name
    draft: Any = None


class WorkflowUpdate(BaseModel):
    name: Name | None = None
    draft: Any = None
    max_concurrent_runs: PositiveInt | None = None
    on_limit: OnLimit | None = None
    run_timeout_s: RunTimeoutSeconds | None = None
    # The Workflow's output Expression (JSONata over {trigger, steps}); null clears it. It becomes
    # the Run's output when the Run succeeds, and a Child Run's output for its parent (ticket 51).
    output_expression: str | None = None


def _default_draft() -> dict[str, Any]:
    return {"schema_version": 1, "nodes": [], "edges": []}


def _draft_size(draft: Any) -> int:
    """Bytes of the compact JSON encoding, the size rule 9 measures."""
    return len(json.dumps(draft, separators=(",", ":")).encode("utf-8"))


def _quotas(request: Request) -> Quotas:
    settings: Settings = request.app.state.settings
    return settings.quotas()


# Codes that refuse a save outright. Every other validation error is saved with the draft.
STORAGE_LIMIT_CODES = frozenset({"graph_too_large", "node_quota"})


def _analyze_draft(request: Request, draft: Any) -> list[dict[str, str]]:
    """Every validation error of a draft, in the problem `errors` format. [] when valid."""
    registry: NodeRegistry = request.app.state.node_registry
    expressions: Expressions = request.app.state.expressions
    _, errors = validate_graph(
        draft,
        RegistryCatalog(registry),
        raw_size_bytes=_draft_size(draft),
        analyzer=JsonataReferences(expressions),
        node_quota=_quotas(request).nodes_per_workflow,
    )
    return [error.to_dict() for error in errors]


def _store_draft(request: Request, draft: Any) -> list[dict[str, str]]:
    """Checks a draft about to be saved and returns its issues, which the save returns too.

    Refused with 422 when it is not a JSON object or breaks a storage limit. Other problems do
    not refuse the save; they are returned as issues.
    """
    if not isinstance(draft, dict):
        raise ProblemError(
            422,
            "graph_invalid",
            "The workflow draft is invalid",
            errors=[
                {
                    "path": "",
                    "code": "invalid_shape",
                    "message": "The draft must be a JSON object",
                }
            ],
        )
    issues = _analyze_draft(request, draft)
    if any(issue["code"] in STORAGE_LIMIT_CODES for issue in issues):
        raise ProblemError(
            422,
            "graph_invalid",
            "The workflow draft is invalid",
            errors=issues,
        )
    return issues


def _validate_draft(request: Request, draft: Any) -> None:
    """Strict check for publishing and Run creation: any validation error refuses it."""
    issues = _analyze_draft(request, draft)
    if issues:
        raise ProblemError(
            422,
            "graph_invalid",
            "The workflow draft is invalid",
            errors=issues,
        )


def _check_run_timeout(request: Request, run_timeout_s: int) -> None:
    """The run timeout may not exceed the Workspace's `max_run_timeout_s` quota. Refused with the
    same 422 shape as a request-model error."""
    limit = _quotas(request).max_run_timeout_s
    if run_timeout_s > limit:
        raise ProblemError(
            422,
            "request_invalid",
            "Request body or parameters are invalid",
            errors=[
                {
                    "path": "/run_timeout_s",
                    "code": "less_than_equal",
                    "message": f"Input should be less than or equal to {limit}",
                }
            ],
        )


def _check_output_expression(request: Request, expression: str) -> None:
    """The output Expression must parse. Its references are not checked here: it runs against the
    Run's own Steps, which a Draft may not have yet."""
    expressions: Expressions = request.app.state.expressions
    try:
        expressions.parse(expression)
    except ExpressionError as exc:
        raise ProblemError(
            422,
            "graph_invalid",
            "The workflow output expression is invalid",
            errors=[
                {"path": "/output_expression", "code": exc.code, "message": exc.message},
            ],
        ) from exc


def _reject_explicit_nulls(body: WorkflowUpdate) -> None:
    nulls = [
        field
        for field in _NOT_NULL_ON_PATCH
        if field in body.model_fields_set and getattr(body, field) is None
    ]
    if nulls:
        raise ProblemError(
            422,
            "request_invalid",
            "Request body or parameters are invalid",
            errors=[
                {
                    "path": f"/{field}",
                    "code": "null_not_allowed",
                    "message": f"{field} cannot be null",
                }
                for field in nulls
            ],
        )


@router.get("/workflows")
async def list_workflows(
    ctx: RequestContextDep,
    engine: EngineDep,
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
    include_archived: bool = False,
) -> dict[str, Any]:
    query = select(*_COLUMNS).order_by(workflows.c.id.desc()).limit(limit + 1)
    if cursor is not None:
        query = query.where(workflows.c.id < cursor)
    if not include_archived:
        query = query.where(workflows.c.archived_at.is_(None))
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    return page(rows, limit, lambda row: row["id"])


@router.get("/workflows/{workflow_id}")
async def get_workflow(
    workflow_id: uuid.UUID,
    request: Request,
    ctx: RequestContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    query = select(*_COLUMNS).where(workflows.c.id == workflow_id)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        row = (await conn.execute(query)).mappings().one_or_none()
    if row is None:
        raise ProblemError(404, "not_found", "Workflow not found")
    return {**dict(row), "draft_issues": _analyze_draft(request, row["draft"])}


@router.post("/workflows", status_code=201)
async def create_workflow(
    body: WorkflowCreate,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    draft = body.draft if "draft" in body.model_fields_set else _default_draft()
    draft_issues = _store_draft(request, draft)

    limit = _quotas(request).workflows
    stmt = (
        insert(workflows)
        .values(
            id=new_id(),
            workspace_id=ctx.workspace_id,
            name=body.name,
            draft=draft,
        )
        .returning(*_COLUMNS)
    )
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        # Lock the Workspace row so two creates cannot both see a free slot.
        await conn.execute(
            select(workspaces.c.id)
            .where(workspaces.c.id == ctx.workspace_id)
            # NO KEY UPDATE: serializes creates without blocking claims or foreign-key checks.
            .with_for_update(key_share=True)
        )
        live = (
            await conn.execute(
                select(func.count()).select_from(workflows).where(workflows.c.archived_at.is_(None))
            )
        ).scalar_one()
        if live >= limit:
            raise quota_problem(QuotaExceeded("workflows", limit))
        row = (await conn.execute(stmt)).mappings().one()
    return {**dict(row), "draft_issues": draft_issues}


@router.patch("/workflows/{workflow_id}")
async def update_workflow(
    workflow_id: uuid.UUID,
    body: WorkflowUpdate,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    _reject_explicit_nulls(body)
    if body.run_timeout_s is not None:
        _check_run_timeout(request, body.run_timeout_s)
    if body.output_expression is not None:
        _check_output_expression(request, body.output_expression)
    draft_issues: list[dict[str, str]] | None = None
    if "draft" in body.model_fields_set:
        draft_issues = _store_draft(request, body.draft)

    # Only the fields the client sent are written, so an explicit null for
    # max_concurrent_runs clears the cap and an omitted field is left alone.
    values: dict[str, Any] = {
        _PATCHABLE_COLUMNS[field]: getattr(body, field)
        for field in body.model_fields_set
        if field in _PATCHABLE_COLUMNS
    }

    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        # Lock the row so an archive cannot land between this check and the update.
        current = (
            await conn.execute(
                select(workflows.c.archived_at)
                .where(workflows.c.id == workflow_id)
                # NO KEY UPDATE, the mode admission uses (runs/admission.py lock_workflow).
                .with_for_update(key_share=True)
            )
        ).one_or_none()
        if current is not None and current.archived_at is not None:
            raise ProblemError(409, "workflow_archived", "The workflow is archived")
        if values:
            values["updated_at"] = APP_NOW
            stmt = (
                update(workflows)
                .where(workflows.c.id == workflow_id)
                .values(**values)
                .returning(*_COLUMNS)
            )
        else:
            stmt = select(*_COLUMNS).where(workflows.c.id == workflow_id)
        row = (await conn.execute(stmt)).mappings().one_or_none()
        if row is not None and "max_concurrent_runs" in values:
            # A raised or cleared cap frees slots now, so queued Runs start now (ticket 30).
            await admit_queued(
                conn,
                workspace_id=ctx.workspace_id,
                workflow_id=workflow_id,
                max_concurrent_runs=row["max_concurrent_runs"],
                run_timeout_s=row["run_timeout_s"],
            )
    if row is None:
        raise ProblemError(404, "not_found", "Workflow not found")
    if draft_issues is None:
        draft_issues = _analyze_draft(request, row["draft"])
    return {**dict(row), "draft_issues": draft_issues}
