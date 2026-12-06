"""Resident-memory reporting and a watchdog that warns when RSS exceeds a budget.

The production budget is tight (about 500 MB for app plus Postgres, set for Railway's free plan
and kept on the VM, ADR-0011), so the
app logs a WARNING when its own RSS crosses the configured threshold. RSS is read from
/proc/self/status, so this only works on Linux; elsewhere it reports None and the watchdog ends.
"""

import asyncio
import logging
from pathlib import Path

_STATUS_PATH = Path("/proc/self/status")
_BYTES_PER_MB = 1024 * 1024


def current_rss_bytes() -> int | None:
    """Return this process's resident set size in bytes, or None if /proc is unavailable."""
    try:
        text = _STATUS_PATH.read_text(encoding="ascii")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line.split()
            # Format: "VmRSS:    12345 kB"
            if len(parts) >= 2 and parts[1].isdigit():
                return int(parts[1]) * 1024
            return None
    return None


async def rss_watchdog(threshold_bytes: int, interval_s: float, log: logging.Logger) -> None:
    """Check RSS every interval_s seconds and log a WARNING while it exceeds threshold_bytes.

    Runs until cancelled. If RSS cannot be read on this platform, it logs once and returns.
    """
    if current_rss_bytes() is None:
        log.info("RSS watchdog disabled: /proc/self/status is not available")
        return
    while True:
        rss = current_rss_bytes()
        if rss is not None and rss > threshold_bytes:
            log.warning(
                "RSS %.1f MB exceeds the %.1f MB warning threshold",
                rss / _BYTES_PER_MB,
                threshold_bytes / _BYTES_PER_MB,
            )
        await asyncio.sleep(interval_s)
