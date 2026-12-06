"""Test Runs (spec "Draft and Publish", ticket 46).

A Test Run snapshots the Draft into a hidden `kind=test` Workflow Version and runs it. The Draft
must pass the same strict validation as Publish. The Version is deduplicated by content hash: the
same Draft always reuses one test Version, and a changed Draft gets a new one. Test Versions have
their own numbering and never show in version history, and they can never become active.

The Workflow row is locked FOR UPDATE before anything is read or written, so two test requests
for the same Draft cannot both insert a Version. The partial unique index is the backstop.

A Test Run is an ordinary Run: Admission, the daily quotas and the concurrency cap all apply, and
it does not need the Workflow to be enabled. An archived Workflow refuses it with 409.
"""

import uuid
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.api.bodies import pin_bodies
from autoworkflows.api.context import EditorContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.problems import quota_problem
from autoworkflows.api.routes.runs import (
    _RUN_COLUMNS,
    _concurrency_problem,
    _creation_problem,
    _storage_problem,
)
from autoworkflows.api.routes.workflow_versions import _lock_workflow, content_hash
from autoworkflows.api.routes.workflows import _validate_draft
from autoworkflows.domain.graph import Graph
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import runs, workflow_versions
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.registry import RegistryCatalog
from autoworkflows.runs import (
    ConcurrencyLimitReached,
    RunCreationError,
    StorageFull,
    create_run,
)
from autoworkflows.runs.quotas import QuotaExceeded

router = APIRouter(tags=["test runs"])


class TestRunStart(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)


async def _test_version_id(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    digest: str,
    graph: Any,
    output_expression: str | None,
    body_versions: dict[str, str],
) -> uuid.UUID:
    """The hidden test Version with this content hash, created if there is none. Called with the
    Workflow row locked, so the lookup and the insert cannot race."""
    existing = (
        await conn.execute(
            select(workflow_versions.c.id).where(
                workflow_versions.c.workflow_id == workflow_id,
                workflow_versions.c.kind == "test",
                workflow_versions.c.content_hash == digest,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return existing
    version_no = (
        await conn.execute(
            select(func.coalesce(func.max(workflow_versions.c.version_no), 0) + 1).where(
                workflow_versions.c.workflow_id == workflow_id,
                workflow_versions.c.kind == "test",
            )
        )
    ).scalar_one()
    version_id = new_id()
    await conn.execute(
        insert(workflow_versions).values(
            id=version_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            version_no=version_no,
            kind="test",
            graph=graph,
            content_hash=digest,
            output_expression=output_expression,
            body_versions=body_versions,
        )
    )
    return version_id


@router.post("/workflows/{workflow_id}/test-runs", status_code=201)
async def start_test_run(
    workflow_id: uuid.UUID,
    body: TestRunStart,
    request: Request,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    catalog = RegistryCatalog(request.app.state.node_registry)
    quotas = request.app.state.settings.quotas()
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        wf = await _lock_workflow(conn, workflow_id)
        _validate_draft(request, wf["draft"])
        # Test Versions pin their Body Workflows as published ones do (ticket 51, ADR-0009).
        body_versions = await pin_bodies(
            conn,
            root_workflow_id=workflow_id,
            graph=Graph.model_validate(wf["draft"]),
            catalog=catalog,
        )
        digest = content_hash(wf["draft"], wf["output_expression"], body_versions)
        version_id = await _test_version_id(
            conn,
            workspace_id=ctx.workspace_id,
            workflow_id=workflow_id,
            digest=digest,
            graph=wf["draft"],
            output_expression=wf["output_expression"],
            body_versions=body_versions,
        )
        try:
            run_id = await create_run(
                conn,
                workspace_id=ctx.workspace_id,
                workflow_id=workflow_id,
                trigger_kind="test",
                trigger_payload=body.payload,
                catalog=catalog,
                quotas=quotas,
                space=request.app.state.space,
                version_id=version_id,
            )
        except RunCreationError as exc:
            raise _creation_problem(exc) from exc
        except StorageFull as exc:
            raise _storage_problem(exc) from exc
        except QuotaExceeded as exc:
            raise quota_problem(exc) from exc
        except ConcurrencyLimitReached as exc:
            raise _concurrency_problem(exc) from exc
        row = (
            (await conn.execute(select(*_RUN_COLUMNS).where(runs.c.id == run_id))).mappings().one()
        )
    return dict(row)
