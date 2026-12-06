"""Controllable clock for tests.

Production never uses this. The database owns time (ADR-0008): `app_now()` reads the
`app.fake_now` setting when a connection has one, and `build_engine(fake_clock=...)`
sets it on every checkout from this clock.
"""

from datetime import UTC, datetime, timedelta

DEFAULT_START = datetime(2026, 1, 1, tzinfo=UTC)


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError("FakeClock only accepts timezone-aware UTC datetimes")
    return value


class FakeClock:
    def __init__(self, start: datetime = DEFAULT_START) -> None:
        self._now = _require_utc(start)

    def now(self) -> datetime:
        return self._now

    def set(self, instant: datetime) -> None:
        self._now = _require_utc(instant)

    def advance(self, delta: timedelta) -> None:
        self._now = self._now + delta
