"""Defaults of the settings that replaced the hosted plan's limits (docs/local.md)."""

from autoworkflows.infra.settings import Settings


def _settings(**overrides: object) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url="postgresql+asyncpg://u:p@localhost/db",
        **overrides,
    )


def test_ordinary_defaults_for_a_machine_you_own() -> None:
    settings = _settings()

    assert settings.worker_concurrency == 16
    assert settings.retention_days == 30
    assert settings.http_strict_network is False
    assert settings.smtp_host is None
    assert settings.smtp_port == 1025
    assert settings.smtp_security == "none"


def test_the_removed_hosted_limits_are_no_settings() -> None:
    fields = set(Settings.model_fields)

    assert not {name for name in fields if "storage" in name}
    # ADR-0018 brought back per-Workspace quotas for the hosted preview only: these five, all off
    # by default.
    quota_fields = {name for name in fields if "quota" in name}
    assert quota_fields == {
        "quota_runs_per_hour",
        "quota_steps_per_minute",
        "quota_max_workflows",
        "quota_max_credentials",
        "quota_min_trigger_interval_s",
    }
    settings = _settings()
    assert all(getattr(settings, name) is None for name in quota_fields)
    assert not {"rss_warn_mb", "rss_check_interval_s", "sse_max_stream_s"} & fields
    assert not {"sse_max_streams_per_workspace", "aw_platform_emails_account_per_day"} & fields


def test_settings_come_from_the_environment(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("RETENTION_DAYS", "90")
    monkeypatch.setenv("HTTP_STRICT_NETWORK", "true")
    monkeypatch.setenv("WORKER_CONCURRENCY", "4")

    settings = _settings()

    assert (settings.retention_days, settings.http_strict_network, settings.worker_concurrency) == (
        90,
        True,
        4,
    )


def test_public_base_url_follows_the_port_unless_set() -> None:
    assert _settings().public_base_url == "http://localhost:8000"
    assert _settings(port=8790).public_base_url == "http://localhost:8790"
    assert (
        _settings(port=8790, public_base_url="https://abc.example").public_base_url
        == "https://abc.example"
    )
