"""Email sender for tests: records every message instead of sending it."""

from autoworkflows.infra.email import EmailMessage


class RecordingEmailSender:
    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)
