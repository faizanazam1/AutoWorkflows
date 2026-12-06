"""RSS reporting and the RSS watchdog. No database: these tests do not request the `db` fixture."""

import asyncio
import logging
import sys

import pytest

from autoworkflows.infra.memory import current_rss_bytes, rss_watchdog

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc/self/status")

LOG = logging.getLogger("tests.memory")


def test_current_rss_bytes_is_a_positive_int() -> None:
    rss = current_rss_bytes()
    assert isinstance(rss, int)
    assert rss > 0


async def _run_watchdog_for(
    caplog: pytest.LogCaptureFixture, threshold_bytes: int, seconds: float
) -> None:
    caplog.set_level(logging.WARNING, logger=LOG.name)
    task = asyncio.create_task(rss_watchdog(threshold_bytes, 0.01, LOG))
    try:
        await asyncio.sleep(seconds)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_watchdog_warns_when_threshold_is_exceeded(caplog: pytest.LogCaptureFixture) -> None:
    await _run_watchdog_for(caplog, threshold_bytes=1, seconds=0.05)

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert warnings, "expected at least one RSS warning"
    assert "MB" in warnings[0].getMessage()
    assert "threshold" in warnings[0].getMessage()


async def test_watchdog_is_silent_under_a_huge_threshold(caplog: pytest.LogCaptureFixture) -> None:
    await _run_watchdog_for(caplog, threshold_bytes=1 << 60, seconds=0.05)

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
