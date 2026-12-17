"""Fixtures for the Node tests."""

from collections.abc import AsyncIterator

import pytest_asyncio

from tests.harness.smtp_server import ScriptedSmtpServer


@pytest_asyncio.fixture(loop_scope="function")
async def smtp_server() -> AsyncIterator[ScriptedSmtpServer]:
    """A scripted SMTP server on 127.0.0.1 with no login."""
    server = ScriptedSmtpServer()
    await server.start()
    try:
        yield server
    finally:
        await server.aclose()
