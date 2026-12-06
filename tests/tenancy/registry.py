"""Tenancy registry: which tables are not tenant tables, and how to make a tenant row.

Every new tenant table must add a factory here. The catalog guard fails the build otherwise.
Factories run on the owner connection (which bypasses RLS) so they can set up any Workspace.
"""

import hashlib
import secrets
import uuid
from collections.abc import Awaitable, Callable

from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import (
    api_keys,
    approvals,
    audit_log,
    credentials,
    memberships,
    poll_seen_keys,
    rate_limit_buckets,
    run_events,
    runs,
    side_effects,
    step_attempts,
    step_runs,
    triggers,
    usage_counters,
    users,
    workflow_versions,
    workflows,
    workspaces,
)

# Tables in schema public that are deliberately not tenant tables, each with its reason.
TENANT_TABLE_ALLOWLIST: dict[str, str] = {
    "alembic_version": "migration bookkeeping, not application data",
    "users": "global identity table: a user can belong to many Workspaces",
    "workspaces": "tenant root: its RLS policy is on id, checked by a dedicated test",
    "sessions": "global login sessions: a token hash and the Workspace the session acts in",
    "email_tokens": "global single-use email links: hold only a token hash, no tenant data",
    "login_attempts": "global failed-login log for throttling: IP and email, no tenant data",
    "crypto_canary": "global encryption canary: one ciphertext that checks the keyring at startup",
    "platform_usage_counters": "global platform email budget per UTC day: metric and count only",
    "jobs": "global system Jobs queue: system work spans Workspaces; workspace_id only names the "
    "Workspace a Job is about, and holds no tenant rows",
    "system_state": "global key/value state: the space guard's cached database size, no tenants",
}

RowFactory = Callable[[AsyncConnection, uuid.UUID], Awaitable[None]]


async def ensure_workspace(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    """Insert the workspace row if it is missing. Parent row for every tenant factory."""
    exists = await conn.execute(select(workspaces.c.id).where(workspaces.c.id == workspace_id))
    if exists.first() is None:
        await conn.execute(insert(workspaces).values(id=workspace_id, name=f"ws-{workspace_id}"))


async def _membership_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    user_id = new_id()
    await conn.execute(insert(users).values(id=user_id, email=f"user-{user_id}@example.test"))
    await conn.execute(
        insert(memberships).values(
            id=new_id(),
            workspace_id=workspace_id,
            user_id=user_id,
            role="owner",
        )
    )


async def _audit_log_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(audit_log).values(
            id=new_id(),
            workspace_id=workspace_id,
            action="workspace.settings_changed",
            target_type="workspace",
            target_id=str(workspace_id),
            diff={},
        )
    )


async def _workflow_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(workflows).values(
            id=new_id(),
            workspace_id=workspace_id,
            name="Test workflow",
            draft={"schema_version": 1, "nodes": [], "edges": []},
        )
    )


async def _api_key_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(api_keys).values(
            id=new_id(),
            workspace_id=workspace_id,
            name="Test key",
            prefix=secrets.token_hex(4),
            secret_hash=hashlib.sha256(secrets.token_bytes(32)).digest(),
            role="viewer",
        )
    )


async def _workflow_version_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    workflow_id = new_id()
    draft = {"schema_version": 1, "nodes": [], "edges": []}
    await conn.execute(
        insert(workflows).values(
            id=workflow_id,
            workspace_id=workspace_id,
            name="Versioned test workflow",
            draft=draft,
        )
    )
    await conn.execute(
        insert(workflow_versions).values(
            id=new_id(),
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            version_no=1,
            kind="published",
            graph=draft,
            content_hash=hashlib.sha256(b"test").hexdigest(),
        )
    )


async def _run_chain(conn: AsyncConnection, workspace_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    """A Workflow, a Version, a Run and one Step under Workspace `workspace_id`.

    Returns (run_id, step_id). Used by the factories of the three engine tables.
    """
    await ensure_workspace(conn, workspace_id)
    workflow_id, version_id, run_id, step_id = new_id(), new_id(), new_id(), new_id()
    draft = {"schema_version": 1, "nodes": [], "edges": []}
    await conn.execute(
        insert(workflows).values(
            id=workflow_id,
            workspace_id=workspace_id,
            name="Engine test workflow",
            draft=draft,
        )
    )
    await conn.execute(
        insert(workflow_versions).values(
            id=version_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            version_no=1,
            kind="published",
            graph=draft,
            content_hash=hashlib.sha256(b"engine").hexdigest(),
        )
    )
    await conn.execute(
        insert(runs).values(
            id=run_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            workflow_version_id=version_id,
            status="succeeded",
            trigger_kind="manual",
            trigger_payload={},
            lineage_id=run_id,
            deadline_at=text("app_now() + interval '1 day'"),
        )
    )
    await conn.execute(
        insert(step_runs).values(
            id=step_id,
            workspace_id=workspace_id,
            run_id=run_id,
            node_key="start",
            node_type="test.scripted",
            type_version=1,
            status="succeeded",
            pending_deps=0,
        )
    )
    return run_id, step_id


async def _run_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await _run_chain(conn, workspace_id)


async def _step_run_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await _run_chain(conn, workspace_id)


async def _step_attempt_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    run_id, step_id = await _run_chain(conn, workspace_id)
    await conn.execute(
        insert(step_attempts).values(
            id=new_id(),
            workspace_id=workspace_id,
            step_id=step_id,
            run_id=run_id,
            attempt_no=1,
            outcome="succeeded",
        )
    )


async def _trigger_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    workflow_id = new_id()
    await conn.execute(
        insert(workflows).values(
            id=workflow_id,
            workspace_id=workspace_id,
            name="Triggered test workflow",
            draft={"schema_version": 1, "nodes": [], "edges": []},
        )
    )
    await conn.execute(
        insert(triggers).values(
            id=new_id(),
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            kind="webhook",
            config={},
            webhook_token=secrets.token_urlsafe(32),
        )
    )


async def _usage_counter_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(usage_counters).values(
            id=new_id(),
            workspace_id=workspace_id,
            metric="runs",
            window_start=text("date_trunc('day', app_now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"),
            count=0,
        )
    )


async def _run_event_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    run_id, _step_id = await _run_chain(conn, workspace_id)
    await conn.execute(
        insert(run_events).values(
            id=new_id(),
            workspace_id=workspace_id,
            run_id=run_id,
            seq=1,
            kind="run_status",
            data={"status": "succeeded"},
        )
    )


async def _credential_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    # Placeholder ciphertext: the catalog guard only checks shape, not decryption.
    await conn.execute(
        insert(credentials).values(
            id=new_id(),
            workspace_id=workspace_id,
            name=f"cred-{secrets.token_hex(4)}",
            kind="bearer",
            key_version="v1",
            nonce=secrets.token_bytes(12),
            ciphertext=secrets.token_bytes(48),
        )
    )


async def _side_effect_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(side_effects).values(
            id=new_id(),
            workspace_id=workspace_id,
            key=f"{new_id()}:mail",
            kind="email",
            status="pending",
        )
    )


async def _rate_limit_bucket_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    await conn.execute(
        insert(rate_limit_buckets).values(
            id=new_id(),
            workspace_id=workspace_id,
            bucket_key=f"test-{secrets.token_hex(4)}",
            tokens=1.0,
            updated_at=text("app_now()"),
        )
    )


async def _approval_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    run_id, step_id = await _run_chain(conn, workspace_id)
    workflow_id = (
        await conn.execute(select(runs.c.workflow_id).where(runs.c.id == run_id))
    ).scalar_one()
    await conn.execute(
        insert(approvals).values(
            id=new_id(),
            workspace_id=workspace_id,
            run_id=run_id,
            step_id=step_id,
            node_key="gate",
            workflow_id=workflow_id,
            message="Test approval",
            status="pending",
        )
    )


async def _poll_seen_key_row(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    await ensure_workspace(conn, workspace_id)
    workflow_id, trigger_id = new_id(), new_id()
    await conn.execute(
        insert(workflows).values(
            id=workflow_id,
            workspace_id=workspace_id,
            name="Polled test workflow",
            draft={"schema_version": 1, "nodes": [], "edges": []},
        )
    )
    await conn.execute(
        insert(triggers).values(
            id=trigger_id,
            workspace_id=workspace_id,
            workflow_id=workflow_id,
            kind="poll",
            config={},
        )
    )
    await conn.execute(
        insert(poll_seen_keys).values(
            id=new_id(),
            workspace_id=workspace_id,
            trigger_id=trigger_id,
            key_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest(),
        )
    )


TENANT_ROW_FACTORIES: dict[str, RowFactory] = {
    "rate_limit_buckets": _rate_limit_bucket_row,
    "side_effects": _side_effect_row,
    "credentials": _credential_row,
    "memberships": _membership_row,
    "audit_log": _audit_log_row,
    "workflows": _workflow_row,
    "api_keys": _api_key_row,
    "workflow_versions": _workflow_version_row,
    "runs": _run_row,
    "step_runs": _step_run_row,
    "step_attempts": _step_attempt_row,
    "triggers": _trigger_row,
    "run_events": _run_event_row,
    "usage_counters": _usage_counter_row,
    "approvals": _approval_row,
    "poll_seen_keys": _poll_seen_key_row,
}
