"""Email sender for tests: records every message instead of sending it."""

from autoworkflows.infra.email import EmailMessage, EmailSendResult


class RecordingEmailSender:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> EmailSendResult:
        self.sent.append(message)
        return EmailSendResult(message_id=None, delivery="logged")
