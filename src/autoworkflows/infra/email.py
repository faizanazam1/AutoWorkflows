"""Outbound email behind one interface. This ticket ships only the console backend.

Tests use a recording sender (tests/harness/email.py). The real provider comes later.
"""

import logging
from dataclasses import dataclass
from typing import Literal, Protocol

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    category: Literal["account", "workflow"]
    reply_to: str | None = None


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class ConsoleEmailSender:
    """Writes each message to the log instead of sending it."""

    async def send(self, message: EmailMessage) -> None:
        logger.info(
            "email (%s) to=%s subject=%r\n%s",
            message.category,
            message.to,
            message.subject,
            message.text,
        )
