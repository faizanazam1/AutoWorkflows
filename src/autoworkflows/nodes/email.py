"""Email Node (ticket 39, spec "Node types" and "Email").

The Node sends one email to the addresses in `to`, anyone's. With an `smtp` Credential it speaks
SMTP to that server (the compose file's mail catcher, or a real provider). Without one it uses the
engine's own sender: Brevo when `BREVO_API_KEY` is set, otherwise the message is written to the
log. The recipient parsing is the domain's; the send itself is the engine's (ctx.email). Before
sending, the Node records the send under the Lineage key (ctx.side_effect): a Step whose record is
done returns the recorded result and sends nothing, so a retry or a Replay on the same Lineage
does not send twice.

The record is written as pending before the send and done after it. A crash between the send and
the done write leaves the record pending, so the next Attempt sends again. That window is the known
duplicate case, and the provider has no idempotency header to close it (Brevo).
"""

import uuid
from typing import ClassVar, cast

from pydantic import BaseModel

from autoworkflows.domain.email_addresses import RecipientError, parse_recipients
from autoworkflows.nodes.sdk import (
    Complete,
    CredentialUnreadable,
    EmailFailed,
    EmailRefused,
    Fail,
    MissingCredential,
    NodeResult,
    NodeType,
    SmtpSecurity,
    SmtpServer,
    StepContext,
    credential_field,
    template_field,
)

KIND = "email"
SMTP_KIND = "smtp"
# Set on the output of a send the service only wrote to its log (delivery "logged").
LOGGED_NOTE = "No mail server is configured; the message was written to the server log only."


class EmailConfig(BaseModel):
    # One address or several, separated by commas.
    to: str = template_field(min_length=1, max_length=2000)
    subject: str = template_field(min_length=1, max_length=200)
    body: str = template_field(min_length=1, max_length=10_000)
    # An `smtp` Credential. None: the engine's own sender (Brevo, or the log).
    credential_id: uuid.UUID | None = credential_field((SMTP_KIND,))


class EmailNode(NodeType):
    type: ClassVar[str] = "email"
    version: ClassVar[int] = 1
    Config = EmailConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    literal_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)
    credential_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, EmailConfig)
        try:
            recipients = parse_recipients(config.to)
        except RecipientError as exc:
            return Fail("email_invalid_recipient", str(exc), retryable=False)
        smtp: SmtpServer | None = None
        if config.credential_id is not None:
            loaded = await _load_smtp(ctx, config.credential_id)
            if isinstance(loaded, Fail):
                return loaded
            smtp = loaded

        record = await ctx.side_effect.begin(ctx.idempotency_key, KIND)
        if record.done:
            return Complete(output=record.result)

        try:
            receipt = await ctx.email.send(config.subject, config.body, to=recipients, smtp=smtp)
        except EmailRefused as exc:
            return Fail(exc.code, exc.message, retryable=False)
        except EmailFailed as exc:
            return Fail(
                exc.error_class,
                exc.message,
                retryable=exc.retryable,
                retry_after_s=exc.retry_after_s,
            )

        result: dict[str, str | None] = {
            "message_id": receipt.message_id,
            "delivery": receipt.delivery,
        }
        if receipt.delivery == "logged":
            result["note"] = LOGGED_NOTE
        await ctx.side_effect.finish(ctx.idempotency_key, result)
        return Complete(output=result)


async def _load_smtp(ctx: StepContext, credential_id: uuid.UUID) -> SmtpServer | Fail:
    try:
        credential = await ctx.credentials.get(credential_id)
    except MissingCredential:
        return Fail("missing_credential", "the credential does not exist in this workspace")
    except CredentialUnreadable:
        return Fail("credential_unreadable", "the credential could not be decrypted")
    if credential.kind != SMTP_KIND:
        return Fail(
            "credential_kind_mismatch",
            f"a {credential.kind} credential cannot be used to send email",
            retryable=False,
        )
    secret = credential.secret
    return SmtpServer(
        host=secret["host"],
        port=int(secret["port"]),
        username=secret["username"],
        password=secret["password"],
        security=cast(SmtpSecurity, secret["security"]),
    )
