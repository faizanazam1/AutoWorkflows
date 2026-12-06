"""The resume-token lookup policy (ticket 49, migration 0027): POST /hooks/resume/{token} finds the
waiting Step before the Workspace is known. The SELECT-only resume_token_lookup policy matches
only the hash the caller set in app.resume_token_hash, and tenant_isolation still guards every
other read and every write.
"""

from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.resume_tokens import resume_token_hash
from autoworkflows.infra.schema import step_runs
from autoworkflows.infra.tenancy import tenant_transaction
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow


async def _set_hash(conn: AsyncConnection, token_hash: str) -> None:
    await conn.execute(
        text("SELECT set_config('app.resume_token_hash', :h, true)"), {"h": token_hash}
    )


async def _waiting_row(db: TestDatabase, workspace_id: Any) -> tuple[str, str]:
    """(resume_token_hash, workspace_id) of the one waiting Wait in the Workspace, read as owner."""
    async with db.owner_engine.begin() as conn:
        row = (
            await conn.execute(
                select(step_runs.c.resume_token_hash, step_runs.c.workspace_id).where(
                    step_runs.c.workspace_id == workspace_id,
                    step_runs.c.node_key == "wait",
                )
            )
        ).one()
    assert row.resume_token_hash is not None
    return row.resume_token_hash, str(row.workspace_id)


async def test_the_lookup_policy_finds_a_wait_in_another_workspace_only_by_its_hash(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    owner = await workspace_factory.create()
    other = await workspace_factory.create()
    editor = await as_workspace(owner.id, "editor")
    workflow_id = await publish_workflow(editor, graph([node("wait", "wait")]))
    started = await editor.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert started.status_code == 201, started.text
    await engine_harness.run_until_idle()

    token_hash, _ = await _waiting_row(db, owner.id)
    assert len(token_hash) == 64  # sha256 hex
    other_ws = str(other.id)

    async with tenant_transaction(db.api_engine, other.id) as conn:
        # Another Workspace, without the lookup GUC: the row is invisible.
        assert (
            await conn.execute(select(step_runs.c.id).where(step_runs.c.node_key == "wait"))
        ).first() is None

    async with tenant_transaction(db.api_engine, other.id) as conn:
        # Another Workspace, with the GUC set to the hash: the lookup policy finds the row.
        await _set_hash(conn, token_hash)
        found = (
            await conn.execute(
                select(step_runs.c.workspace_id, step_runs.c.status).where(
                    step_runs.c.resume_token_hash == token_hash
                )
            )
        ).one()
        assert str(found.workspace_id) == str(owner.id)
        assert found.status == "waiting"
        assert other_ws != str(found.workspace_id)

    async with tenant_transaction(db.api_engine, other.id) as conn:
        # The lookup policy is SELECT-only: a write to the other Workspace's row touches nothing.
        await _set_hash(conn, token_hash)
        result = await conn.execute(
            update(step_runs)
            .where(step_runs.c.resume_token_hash == token_hash)
            .values(status="cancelled")
        )
        assert result.rowcount == 0

    async with tenant_transaction(db.api_engine, other.id) as conn:
        # A different hash finds nothing, even with the GUC set.
        await _set_hash(conn, resume_token_hash("some other token"))
        assert (
            await conn.execute(
                select(step_runs.c.id).where(step_runs.c.resume_token_hash == token_hash)
            )
        ).first() is None
