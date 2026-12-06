"""Resume intake: POST /hooks/resume/{token} continues a waiting Wait Step (ticket 49, spec "Durable
waits"). The API layer calls `accept_resume` and maps WebhookError to a problem response.

Two steps, like webhook intake:
  1. Find the waiting Step by the token's hash. This runs before the Workspace is known, so it
     uses the SELECT-only resume_token_lookup policy, keyed on app.resume_token_hash (0027).
  2. In the Step's Workspace, lock the Run first, then the Step (the lock order), and resume it if
     it is still waiting and its token is unused. The body becomes the resume's payload, the Step
     is queued now, and step_ready is notified in the same transaction.

Answers, as WebhookError: 404 unknown_resume_token (no Step has this token); 409 already_resumed
(this token resumed the Step before); 409 not_waiting (the Step left waiting: timed out, cancelled
or finished); 413 payload_too_large (over 1 MiB, before the body is read further); 415 and 400 as
webhook intake for the body's media type.

The token is never written to Run events, the Step's input or any log: only its hash is stored, and
the resume's step_status event names the status change alone.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.domain.resume_tokens import resume_token_hash
from autoworkflows.infra.schema import APP_NOW, runs, step_runs
from autoworkflows.infra.tenancy import global_transaction, tenant_transaction
from autoworkflows.runs.events import append_events, step_status_event
from autoworkflows.triggers.webhook import WebhookError, parse_body, read_body


@dataclass(frozen=True)
class ResumeResult:
    run_id: uuid.UUID
    step_id: uuid.UUID


@dataclass(frozen=True)
class _WaitLocation:
    step_id: uuid.UUID
    run_id: uuid.UUID
    workspace_id: uuid.UUID


async def locate_wait(engine: AsyncEngine, token_hash: str) -> _WaitLocation | None:
    """Find the Step whose resume token hashes to `token_hash`, through the SELECT-only
    resume_token_lookup policy. The GUC is local to this transaction."""
    async with global_transaction(engine) as conn:
        await conn.execute(
            text("SELECT set_config('app.resume_token_hash', :h, true)"), {"h": token_hash}
        )
        row = (
            (
                await conn.execute(
                    select(step_runs.c.id, step_runs.c.run_id, step_runs.c.workspace_id).where(
                        step_runs.c.resume_token_hash == token_hash
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    return _WaitLocation(step_id=row["id"], run_id=row["run_id"], workspace_id=row["workspace_id"])


async def accept_resume(
    engine: AsyncEngine,
    *,
    token: str,
    content_type: str | None,
    content_length: str | None,
    stream: AsyncIterator[bytes],
) -> ResumeResult:
    """Handle one call to /hooks/resume/{token}. Raises WebhookError for every refusal."""
    location = await locate_wait(engine, resume_token_hash(token))
    if location is None:
        raise WebhookError(404, "unknown_resume_token", "No waiting Step matches this URL")

    raw = await read_body(stream, content_length)
    payload: Any = None if not raw.strip() else parse_body(content_type, raw)

    async with tenant_transaction(engine, location.workspace_id) as conn:
        # Lock order: the Run first, then the Step (engine-design.md "Lock order").
        await conn.execute(select(runs.c.id).where(runs.c.id == location.run_id).with_for_update())
        step = (
            (
                await conn.execute(
                    select(
                        step_runs.c.status,
                        step_runs.c.node_key,
                        step_runs.c.resume_token_used_at,
                    )
                    .where(
                        step_runs.c.id == location.step_id,
                        step_runs.c.resume_token_hash == resume_token_hash(token),
                    )
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if step is None:
            raise WebhookError(404, "unknown_resume_token", "No waiting Step matches this URL")
        if step["resume_token_used_at"] is not None:
            raise WebhookError(409, "already_resumed", "This resume URL has already been used")
        if step["status"] != "waiting":
            raise WebhookError(
                409, "not_waiting", "The Step is no longer waiting, so this URL cannot resume it"
            )
        await conn.execute(
            update(step_runs)
            .where(step_runs.c.id == location.step_id)
            .values(
                status="queued",
                available_at=APP_NOW,
                resume={"reason": "webhook", "payload": payload},
                resume_token_used_at=APP_NOW,
                resume_url_key_version=None,
                resume_url_nonce=None,
                resume_url_ciphertext=None,
                updated_at=APP_NOW,
            )
        )
        await append_events(
            conn,
            location.run_id,
            location.workspace_id,
            [
                step_status_event(
                    step_id=location.step_id, node_key=step["node_key"], status="queued"
                )
            ],
        )
        await conn.execute(text("SELECT pg_notify('step_ready', '')"))
    return ResumeResult(run_id=location.run_id, step_id=location.step_id)
