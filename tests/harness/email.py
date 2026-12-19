"""Email sender for tests: records every message instead of sending it."""

from autoworkflows.infra.email import EmailMessage, EmailSendResult


class RecordingEmailSender:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(
        self, message: EmailMessage, *, idempotency_key: str | None = None
    ) -> EmailSendResult:
        del idempotency_key
        self.sent.append(message)
        return EmailSendResult(message_id=None, delivery="logged")
