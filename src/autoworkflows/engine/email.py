"""The engine's side of the Email Node: its email port and its side-effect store, per Attempt.

Both are ports of the StepContext (nodes/sdk.py). Executors never see the database; the
side-effect store does, through the aw_api engine with the Step's Workspace set (ADR-0005), so RLS
applies.

One send (EngineEmail.send): when the Node names an `smtp` Credential (its server arrives as
`smtp`), the message goes through a SmtpEmailSender for that server. Otherwise it goes through the
service's own sender: Brevo with a key, the default SMTP server when one is configured, the log
otherwise. A provider failure is an EmailFailed whose retryability the engine's retry rules use.
"""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.infra.email import (
    EmailDeliveryError,
    EmailMessage,
    EmailSender,
    EmailSendResult,
    ResendEmailSender,
    SmtpEmailSender,
)
from autoworkflows.infra.http import GuardedHttpClient, SsrfPolicy
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, side_effects
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.sdk import (
    EmailFailed,
    EmailReceipt,
    ResendServer,
    SideEffectRecord,
    SmtpServer,
)


@dataclass(frozen=True)
class EmailService:
    """What the Worker needs to send Workflow email: the default backend, the sender identity
    (used with every backend, SMTP Credentials included), the Reply-To of every message, and the
    guarded HTTP client the Resend transport posts through (`resend` Credentials)."""

    sender: EmailSender
    from_address: str = "noreply@example.com"
    from_name: str = "AutoWorkflows"
    reply_to: str | None = None
    client: GuardedHttpClient | None = None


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
    """EmailPort for one Attempt: picks the backend, then sends. `policy` is the Worker's outbound
    network policy; an `smtp` Credential's host is checked against it (ticket 10)."""

    def __init__(self, service: EmailService, *, policy: SsrfPolicy) -> None:
        self._service = service
        self._policy = policy

    async def send(
        self,
        subject: str,
        text: str,
        *,
        to: tuple[str, ...],
        smtp: SmtpServer | None = None,
        resend: ResendServer | None = None,
        idempotency_key: str | None = None,
    ) -> EmailReceipt:
        message = EmailMessage(
            to=", ".join(to),
            subject=subject,
            text=text,
            category="workflow",
            reply_to=self._service.reply_to,
        )
        if smtp is not None:
            sender: EmailSender = self._smtp_sender(smtp)
        elif resend is not None:
            sender = self._resend_sender(resend)
        else:
            sender = self._service.sender
        try:
            sent = await sender.send(message, idempotency_key=idempotency_key)
        except EmailDeliveryError as exc:
            raise EmailFailed(
                exc.kind,
                exc.message,
                retryable=exc.retryable,
                retry_after_s=exc.retry_after_s,
            ) from exc
        return EmailReceipt(message_id=sent.message_id, delivery=sent.delivery)

    def _resend_sender(self, resend: ResendServer) -> EmailSender:
        if self._service.client is None:
            # Built without a guarded client (no provider HTTP): the Step fails, fatally, below.
            return _UnavailableSender()
        return ResendEmailSender(
            self._service.client,
            api_key=resend.api_key,
            sender_email=resend.from_address,
        )

    def _smtp_sender(self, smtp: SmtpServer) -> EmailSender:
        return SmtpEmailSender(
            host=smtp.host,
            port=smtp.port,
            username=smtp.username,
            password=smtp.password,
            security=smtp.security,
            sender_email=self._service.from_address,
            sender_name=self._service.from_name,
            policy=self._policy,
        )


class _UnavailableSender:
    """A sender for a transport this service cannot reach. It fails the send, fatally."""

    async def send(
        self, message: EmailMessage, *, idempotency_key: str | None = None
    ) -> EmailSendResult:
        del message, idempotency_key
        raise EmailDeliveryError(
            "email_not_configured",
            "this deployment cannot reach the email provider",
            retryable=False,
        )


class UnconfiguredEmail:
    """EmailPort when the Worker has no EmailService. Fails every send, fatally."""

    async def send(
        self,
        subject: str,
        text: str,
        *,
        to: tuple[str, ...],
        smtp: SmtpServer | None = None,
        resend: ResendServer | None = None,
        idempotency_key: str | None = None,
    ) -> EmailReceipt:
        del subject, text, to, smtp, resend, idempotency_key
        raise EmailFailed(
            "email_not_configured",
            "this deployment has no email service configured",
            retryable=False,
        )
