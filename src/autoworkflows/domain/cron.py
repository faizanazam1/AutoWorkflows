"""Cron evaluation (ticket 36, spec "Triggers"): a pure function of an expression, a timezone and an
instant. No I/O, no clock: the caller passes `after` (the database's app_now(), ADR-0008).

Syntax: the standard five fields, minute hour day-of-month month day-of-week. Each field is a
comma-separated list of `*`, `N`, `A-B`, `*/N` and `A-B/N`. Day of week is 0-7, with 0 and 7 both
Sunday. A field that starts with `*` is unrestricted. When both day fields are restricted, a day
matches if either does (the standard rule). Otherwise both must match.

Time: the expression is evaluated in wall-clock time in the given zone, then converted to UTC.
A wall-clock time that does not exist (the spring-forward gap) never fires. A wall-clock time that
occurs twice (the fall-back overlap) fires once, at its first instant (fold=0). The search steps
over days, months and hours, not minutes, so a rarely matching expression is cheap.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CODE_INVALID = "cron_invalid"
CODE_TIMEZONE_INVALID = "timezone_invalid"
CODE_INTERVAL_TOO_SHORT = "cron_interval_too_short"

# The minimum gap between two consecutive fires (the `min_schedule_interval_s` quota) is checked
# over the next INTERVAL_CHECK_FIRES fires from a fixed reference (so the answer does not depend
# on when the check runs).
INTERVAL_CHECK_FIRES = 100
INTERVAL_REFERENCE = datetime(2000, 1, 1, tzinfo=UTC)

# The Gregorian calendar repeats every 400 years, so a search longer than that never finds a fire.
_SEARCH_HORIZON = timedelta(days=146_097)
_MAX_EXPRESSION_LENGTH = 200

# (name, low, high). Day of week is parsed 0-7 and normalised to 0-6 below.
_FIELD_RANGES = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("day of month", 1, 31),
    ("month", 1, 12),
    ("day of week", 0, 7),
)


class CronError(Exception):
    """An expression or timezone cannot be used. `code` is one of the CODE_* constants."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CronExpression:
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    day_of_month_restricted: bool
    day_of_week_restricted: bool


def _invalid(message: str) -> CronError:
    return CronError(CODE_INVALID, message)


def _parse_number(text: str, name: str) -> int:
    if not text or not text.isascii() or not text.isdigit():
        raise _invalid(f"the {name} field has '{text}', which is not a number")
    return int(text)


def _parse_field(text: str, name: str, low: int, high: int) -> frozenset[int]:
    values: set[int] = set()
    for item in text.split(","):
        values |= _parse_item(item, name, low, high)
    return frozenset(values)


def _parse_item(item: str, name: str, low: int, high: int) -> set[int]:
    if not item:
        raise _invalid(f"the {name} field has an empty list item")
    base, slash, step_text = item.partition("/")
    if slash:
        step = _parse_number(step_text, name)
        if step < 1:
            raise _invalid(f"the {name} field has a step of {step}; a step is at least 1")
        if base != "*" and "-" not in base:
            raise _invalid(f"the {name} field supports steps only after '*' or a range")
    else:
        step = 1
    if base == "*":
        start, end = low, high
    elif "-" in base:
        start_text, _, end_text = base.partition("-")
        start = _parse_number(start_text, name)
        end = _parse_number(end_text, name)
        if start > end:
            raise _invalid(f"the {name} range {start}-{end} runs backwards")
    else:
        start = _parse_number(base, name)
        end = start
        if slash:
            raise _invalid(f"the {name} field supports steps only after '*' or a range")
    if start < low or end > high:
        raise _invalid(f"the {name} field is out of range {low}-{high}")
    return set(range(start, end + 1, step))


def parse_expression(expression: str) -> CronExpression:
    """Parse a five-field expression. Raises CronError(cron_invalid) with a message naming the
    field that is wrong."""
    if len(expression) > _MAX_EXPRESSION_LENGTH:
        raise _invalid("the expression is longer than 200 characters")
    fields = expression.split()
    if len(fields) != 5:
        raise _invalid(
            f"the expression has {len(fields)} fields; it needs 5: "
            "minute hour day-of-month month day-of-week"
        )
    minute_text, hour_text, dom_text, month_text, dow_text = fields
    minutes = _parse_field(minute_text, *_FIELD_RANGES[0])
    hours = _parse_field(hour_text, *_FIELD_RANGES[1])
    days_of_month = _parse_field(dom_text, *_FIELD_RANGES[2])
    months = _parse_field(month_text, *_FIELD_RANGES[3])
    dows = _parse_field(dow_text, *_FIELD_RANGES[4])
    return CronExpression(
        minutes=tuple(sorted(minutes)),
        hours=tuple(sorted(hours)),
        days_of_month=days_of_month,
        months=months,
        days_of_week=frozenset(0 if day == 7 else day for day in dows),
        day_of_month_restricted=not dom_text.startswith("*"),
        day_of_week_restricted=not dow_text.startswith("*"),
    )


def parse_timezone(name: str) -> ZoneInfo:
    """An IANA timezone name. Raises CronError(timezone_invalid) for anything else."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CronError(CODE_TIMEZONE_INVALID, f"'{name}' is not an IANA timezone name") from exc


def _day_matches(spec: CronExpression, day: datetime) -> bool:
    dom_ok = day.day in spec.days_of_month
    # isoweekday is Monday=1..Sunday=7; cron counts Sunday as 0.
    dow_ok = day.isoweekday() % 7 in spec.days_of_week
    if spec.day_of_month_restricted and spec.day_of_week_restricted:
        return dom_ok or dow_ok
    return dom_ok and dow_ok


def _next_candidate(spec: CronExpression, wall: datetime, limit: datetime) -> datetime | None:
    """The first wall-clock minute at or after `wall` whose fields all match, or None when that is
    after `limit`. Works on naive wall-clock values; the zone is applied separately (_resolve)."""
    while wall <= limit:
        if wall.month not in spec.months:
            # First day of the next month.
            year = wall.year + (1 if wall.month == 12 else 0)
            wall = datetime(year, wall.month % 12 + 1, 1)
            continue
        if not _day_matches(spec, wall):
            wall = datetime(wall.year, wall.month, wall.day) + timedelta(days=1)
            continue
        hour = _next_in(spec.hours, wall.hour)
        if hour is None:
            wall = datetime(wall.year, wall.month, wall.day) + timedelta(days=1)
            continue
        if hour != wall.hour:
            wall = wall.replace(hour=hour, minute=0)
        minute = _next_in(spec.minutes, wall.minute)
        if minute is None:
            wall = wall.replace(minute=0) + timedelta(hours=1)
            continue
        return wall.replace(minute=minute)
    return None


def _next_in(values: tuple[int, ...], current: int) -> int | None:
    index = bisect_left(values, current)
    return values[index] if index < len(values) else None


def _resolve(wall: datetime, tz: ZoneInfo) -> datetime | None:
    """The UTC instant of a wall-clock time, or None when the time does not exist in `tz`.

    fold=0 gives the first instant of an ambiguous (overlap) time. A gap time maps to an instant
    whose local time is different, so the round trip fails and the time is skipped."""
    instant = wall.replace(tzinfo=tz, fold=0).astimezone(UTC)
    if instant.astimezone(tz).replace(tzinfo=None) != wall:
        return None
    return instant


def next_fire(expression: str, tz: ZoneInfo, after: datetime) -> datetime:
    """The next UTC instant strictly after `after` at which `expression` fires in `tz`.

    Raises CronError(cron_invalid) for a malformed expression or one that never fires."""
    if after.tzinfo is None:
        raise ValueError("next_fire needs a timezone-aware instant")
    spec = parse_expression(expression)
    after_utc = after.astimezone(UTC)
    # The search starts at the wall-clock minute of `after`. A candidate whose first instant is
    # not after `after` (the earlier half of an overlap, or the same minute) is passed over.
    wall = after_utc.astimezone(tz).replace(tzinfo=None, second=0, microsecond=0)
    limit = wall + _SEARCH_HORIZON
    while True:
        candidate = _next_candidate(spec, wall, limit)
        if candidate is None:
            break
        instant = _resolve(candidate, tz)
        if instant is not None and instant > after_utc:
            return instant
        wall = candidate + timedelta(minutes=1)
    raise _invalid("the expression never fires")


def check_schedule(expression: str, timezone: str, *, min_interval_s: int) -> ZoneInfo:
    """Validate an expression and timezone for a Trigger: they parse, the expression fires, and no
    two of the next INTERVAL_CHECK_FIRES fires are closer than `min_interval_s`. Returns the
    zone."""
    tz = parse_timezone(timezone)
    parse_expression(expression)
    fires: list[datetime] = []
    cursor = INTERVAL_REFERENCE
    for _ in range(INTERVAL_CHECK_FIRES):
        cursor = next_fire(expression, tz, cursor)
        fires.append(cursor)
    gaps = [later - earlier for earlier, later in zip(fires, fires[1:], strict=False)]
    shortest = min(gaps)
    if shortest < timedelta(seconds=min_interval_s):
        raise CronError(
            CODE_INTERVAL_TOO_SHORT,
            f"the expression fires {int(shortest.total_seconds())} s apart; "
            f"the minimum interval is {min_interval_s // 60} minutes",
        )
    return tz
