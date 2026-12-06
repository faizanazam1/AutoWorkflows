"""Which EmailSender backend the app uses (spec "Email": Brevo in production, console otherwise)."""

from autoworkflows.infra.email import BrevoEmailSender, ConsoleEmailSender, build_email_sender
from autoworkflows.infra.http import GuardedHttpClient
from autoworkflows.infra.settings import Settings

DATABASE_URL = "postgresql+asyncpg://user:pass@localhost:5432/unused"


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, database_url=DATABASE_URL, **overrides)  # type: ignore[call-arg]


async def test_the_console_backend_is_used_without_a_brevo_key() -> None:
    client = GuardedHttpClient()
    try:
        sender = build_email_sender(_settings(), client)
    finally:
        await client.aclose()

    assert isinstance(sender, ConsoleEmailSender)


async def test_the_brevo_backend_is_used_when_a_key_is_configured() -> None:
    client = GuardedHttpClient()
    try:
        sender = build_email_sender(_settings(brevo_api_key="xkeysib-test"), client)
    finally:
        await client.aclose()

    assert isinstance(sender, BrevoEmailSender)
