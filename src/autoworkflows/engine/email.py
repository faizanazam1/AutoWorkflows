"""The engine's side of the Email Node: its email port and its side-effect store, per Attempt.

Both are ports of the StepContext (nodes/sdk.py). Executors never see the database; these classes
do, through the aw_api engine with the Step's Workspace set (ADR-0005), so RLS applies.

Order of one send (EngineEmail.send):
1. In one tenant transaction: the verified owner address (refuses a guest Workspace or an
   unverified owner), then the Workspace's daily email count and the platform's Workflow share.
   Going over a limit raises, and the transaction rolls back, so nothing stays counted.
2. The transaction has committed; the send runs with no connection held.
A provider failure after step 1 still counts against the budget. That is deliberate: the send
was attempted, and a retry is a new attempt at the provider.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.domain.quotas import EmailBudget
from autoworkflows.infra.email import EmailDeliveryError, EmailMessage, EmailSender
from autoworkflows.infra.email_targets import NoSendTarget, require_send_target
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, side_effects
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.sdk import (
    EmailFailed,
    EmailReceipt,
    EmailRefused,
    SideEffectRecord,
)
from autoworkflows.runs.quotas import QuotaExceeded, reserve_workflow_email


@dataclass(frozen=True)
class EmailService:
    """What the Worker needs to send Workflow email: the backend, the per-Workspace daily limit,
    the platform budget, and the Reply-To of every message."""

    sender: EmailSender
    workspace_per_day: int
    budget: EmailBudget
    reply_to: str | None = None


class EngineSideEffects:
    """SideEffectPort for one Attempt, on the Step's Workspace (side_effects, migration 0019)."""

    def __init__(self, api_engine: AsyncEngine, workspace_id: uuid.UUID) -> None:
        self._api_engine = api_engine
        self._workspace_id = workspace_id

    async def begin(self, key: str, kind: str) -> SideEffectRecord:
        async with tenant_transaction(self._api_engine, self._workspace_id) as conn:
            await conn.execute(
                pg_insert(side_effects)
                .values(
                    id=new_id(),
                    workspace_id=self._workspace_id,
                    key=key,
                    kind=kind,
                    status="pending",
                )
                .on_conflict_do_nothing(index_elements=["workspace_id", "key"])
            )
            row = (
                await conn.execute(
                    select(side_effects.c.status, side_effects.c.result).where(
                        side_effects.c.key == key
                    )
                )
            ).one()
        return SideEffectRecord(done=row.status == "done", result=row.result)

    async def finish(self, key: str, result: Any) -> None:
        async with tenant_transaction(self._api_engine, self._workspace_id) as conn:
            await conn.execute(
                update(side_effects)
                .where(side_effects.c.key == key)
                .values(status="done", result=result, updated_at=APP_NOW)
            )


class EngineEmail:
    """EmailPort for one Attempt: the owner's verified address, the budgets, then the send."""

    def __init__(
        self, service: EmailService, api_engine: AsyncEngine, workspace_id: uuid.UUID
    ) -> None:
        self._service = service
        self._api_engine = api_engine
        self._workspace_id = workspace_id

    async def send(self, subject: str, text: str) -> EmailReceipt:
        try:
            async with tenant_transaction(self._api_engine, self._workspace_id) as conn:
                to = await require_send_target(conn, self._workspace_id)
                await reserve_workflow_email(
                    conn,
                    self._workspace_id,
                    per_workspace=self._service.workspace_per_day,
                    platform_per_day=self._service.budget.workflow_per_day,
                )
        except NoSendTarget as exc:
            raise EmailRefused(exc.code, exc.message) from exc
        except QuotaExceeded as exc:
            raise EmailRefused("quota_exceeded", exc.detail()) from exc

        message = EmailMessage(
            to=to,
            subject=subject,
            text=text,
            category="workflow",
            reply_to=self._service.reply_to,
        )
        try:
            message_id = await self._service.sender.send(message)
        except EmailDeliveryError as exc:
            raise EmailFailed(
                exc.kind,
                exc.message,
                retryable=exc.retryable,
                retry_after_s=exc.retry_after_s,
            ) from exc
        return EmailReceipt(message_id=message_id)


class UnconfiguredEmail:
    """EmailPort when the Worker has no EmailService. Fails every send, fatally."""

    async def send(self, subject: str, text: str) -> EmailReceipt:
        del subject, text
        raise EmailFailed(
            "email_not_configured",
            "this deployment has no email service configured",
            retryable=False,
        )
