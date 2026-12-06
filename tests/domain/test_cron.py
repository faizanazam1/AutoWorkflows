"""Cron evaluation (ticket 36, spec "Triggers" and "Cron"): pure domain, no I/O.

Expressions are standard 5-field crontab syntax evaluated in an IANA timezone. next_fire returns
the next UTC instant strictly after `after`. DST rules: a wall-clock time that does not exist
(spring-forward gap) never fires; one that occurs twice (fall-back overlap) fires once, at the
first (fold=0) instant.
"""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from autoworkflows.domain.cron import (
    CronError,
    check_schedule,
    next_fire,
    parse_expression,
    parse_timezone,
)

NY = ZoneInfo("America/New_York")
LONDON = ZoneInfo("Europe/London")
UTC_ZONE = ZoneInfo("UTC")


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def fires(expression: str, tz: ZoneInfo, after: datetime, count: int) -> list[datetime]:
    out: list[datetime] = []
    cursor = after
    for _ in range(count):
        cursor = next_fire(expression, tz, cursor)
        out.append(cursor)
    return out


# ---- parsing -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expression",
    [
        "* * * * *",
        "*/15 * * * *",
        "0 9-17/4 * * 1-5",
        "0,30 8,20 1,15 * *",
        "5-20/5 * * * *",
        "0 0 * * 7",
        "0 12 * * 5-7",
        "  0   12  *  *  *  ",
    ],
)
def test_valid_expressions_parse(expression: str) -> None:
    parse_expression(expression)


@pytest.mark.parametrize(
    "expression",
    [
        "",
        "* * * *",  # four fields
        "* * * * * *",  # six fields: seconds are not supported
        "60 * * * *",  # minute out of range
        "* 24 * * *",  # hour out of range
        "* * 0 * *",  # day of month starts at 1
        "* * 32 * *",
        "* * * 0 *",  # month starts at 1
        "* * * 13 *",
        "* * * * 8",  # day of week 0-7
        "*/0 * * * *",  # zero step
        "5-1 * * * *",  # reversed range
        "a * * * *",
        "1-2-3 * * * *",
        "*/ * * * *",
        "1,,2 * * * *",
        ", * * * *",
        "L * * * *",  # Quartz-only syntax
        "MON * * * *",  # names are not supported
        "5/10 * * * *",  # a/n is not in the supported syntax
        "1.5 * * * *",
        "-5 * * * *",
    ],
)
def test_invalid_expressions_raise_cron_invalid(expression: str) -> None:
    with pytest.raises(CronError) as info:
        parse_expression(expression)
    assert info.value.code == "cron_invalid"
    assert info.value.message


def test_invalid_expression_message_names_the_field() -> None:
    with pytest.raises(CronError, match="minute"):
        parse_expression("60 * * * *")


def test_parse_timezone_accepts_iana_names() -> None:
    assert parse_timezone("America/New_York") == NY
    assert parse_timezone("UTC") == UTC_ZONE


@pytest.mark.parametrize("name", ["Mars/Olympus", "", "../etc/passwd", "not a zone"])
def test_unknown_timezone_raises_timezone_invalid(name: str) -> None:
    with pytest.raises(CronError) as info:
        parse_timezone(name)
    assert info.value.code == "timezone_invalid"


# ---- field semantics -----------------------------------------------------------------------


def test_steps_lists_and_ranges_in_utc() -> None:
    assert fires("*/15 * * * *", UTC_ZONE, utc(2026, 1, 1, 10, 7), 3) == [
        utc(2026, 1, 1, 10, 15),
        utc(2026, 1, 1, 10, 30),
        utc(2026, 1, 1, 10, 45),
    ]
    assert fires("5-20/5 * * * *", UTC_ZONE, utc(2026, 1, 1, 0, 0), 4) == [
        utc(2026, 1, 1, 0, 5),
        utc(2026, 1, 1, 0, 10),
        utc(2026, 1, 1, 0, 15),
        utc(2026, 1, 1, 0, 20),
    ]
    assert fires("0 9-17/4 * * *", UTC_ZONE, utc(2026, 1, 1, 8, 0), 4) == [
        utc(2026, 1, 1, 9, 0),
        utc(2026, 1, 1, 13, 0),
        utc(2026, 1, 1, 17, 0),
        utc(2026, 1, 2, 9, 0),
    ]
    assert fires("0,30 8,20 * * *", UTC_ZONE, utc(2026, 1, 1, 0, 0), 4) == [
        utc(2026, 1, 1, 8, 0),
        utc(2026, 1, 1, 8, 30),
        utc(2026, 1, 1, 20, 0),
        utc(2026, 1, 1, 20, 30),
    ]


def test_next_fire_is_strictly_after() -> None:
    # Exactly on a fire time, the next one is the following day.
    assert next_fire("0 9 * * *", UTC_ZONE, utc(2026, 1, 1, 9, 0)) == utc(2026, 1, 2, 9, 0)
    # A fraction of a second past the fire time also moves on.
    after = datetime(2026, 1, 1, 9, 0, 0, 500000, tzinfo=UTC)
    assert next_fire("0 9 * * *", UTC_ZONE, after) == utc(2026, 1, 2, 9, 0)


def test_result_is_an_aware_utc_instant() -> None:
    result = next_fire("0 9 * * *", NY, utc(2026, 1, 1, 0, 0))
    assert result.tzinfo is not None
    assert result.utcoffset() == UTC.utcoffset(None)


def test_local_time_is_converted_to_utc() -> None:
    # 09:00 New York in January is 14:00 UTC (EST, UTC-5).
    assert next_fire("0 9 * * *", NY, utc(2026, 1, 1, 0, 0)) == utc(2026, 1, 1, 14, 0)


def test_day_of_month_and_day_of_week_both_restricted_match_either() -> None:
    # Standard cron: the 13th OR a Friday. Jan 2026 Fridays are 2, 9, 16; the 13th is a Tuesday.
    assert fires("0 12 13 * 5", UTC_ZONE, utc(2026, 1, 1), 3) == [
        utc(2026, 1, 2, 12),
        utc(2026, 1, 9, 12),
        utc(2026, 1, 13, 12),
    ]


def test_day_of_month_alone_ignores_day_of_week() -> None:
    assert next_fire("0 12 13 * *", UTC_ZONE, utc(2026, 1, 1)) == utc(2026, 1, 13, 12)


def test_day_of_week_alone_ignores_day_of_month() -> None:
    assert next_fire("0 12 * * 5", UTC_ZONE, utc(2026, 1, 1)) == utc(2026, 1, 2, 12)


def test_unrestricted_day_of_month_step_means_both_must_match() -> None:
    # `*/2` starts with `*`, so the day-of-month field is unrestricted and the two fields AND:
    # odd days that are also Fridays. Jan 2 is a Friday but even; Jan 9 is odd and a Friday.
    assert next_fire("0 12 */2 * 5", UTC_ZONE, utc(2026, 1, 1)) == utc(2026, 1, 9, 12)


def test_sunday_is_zero_or_seven() -> None:
    # Jan 4 2026 is a Sunday.
    assert next_fire("0 12 * * 0", UTC_ZONE, utc(2026, 1, 1)) == utc(2026, 1, 4, 12)
    assert next_fire("0 12 * * 7", UTC_ZONE, utc(2026, 1, 1)) == utc(2026, 1, 4, 12)


def test_day_of_week_range_ending_at_seven_includes_sunday() -> None:
    # 5-7 is Friday, Saturday and Sunday.
    assert fires("0 12 * * 5-7", UTC_ZONE, utc(2026, 1, 1), 3) == [
        utc(2026, 1, 2, 12),
        utc(2026, 1, 3, 12),
        utc(2026, 1, 4, 12),
    ]


def test_feb_29_fires_only_in_leap_years() -> None:
    # After 2026-03-01 the next Feb 29 is 2028 (2100 is not a leap year, 2028 is).
    assert next_fire("0 0 29 2 *", UTC_ZONE, utc(2026, 3, 1)) == utc(2028, 2, 29)


def test_feb_29_on_a_leap_day_moves_to_the_following_leap_year() -> None:
    assert next_fire("0 0 29 2 *", UTC_ZONE, utc(2028, 2, 29)) == utc(2032, 2, 29)


def test_month_rollover_and_year_rollover() -> None:
    assert next_fire("0 0 1 * *", UTC_ZONE, utc(2026, 12, 15)) == utc(2027, 1, 1)


def test_a_never_matching_expression_raises_cron_invalid() -> None:
    with pytest.raises(CronError) as info:
        next_fire("0 0 30 2 *", UTC_ZONE, utc(2026, 1, 1))
    assert info.value.code == "cron_invalid"


def test_next_fire_requires_an_aware_instant() -> None:
    with pytest.raises(ValueError):
        next_fire("0 9 * * *", UTC_ZONE, datetime(2026, 1, 1, 9))


# ---- DST: New York -------------------------------------------------------------------------
# 2026: spring forward Sun 8 Mar, 02:00 EST -> 03:00 EDT (07:00 UTC).
#       fall back    Sun 1 Nov, 02:00 EDT -> 01:00 EST (06:00 UTC), so 01:00-02:00 occurs twice.


def test_spring_forward_gap_time_does_not_fire() -> None:
    # 02:30 on 8 Mar does not exist. The day is skipped, not moved to 03:30.
    after = utc(2026, 3, 8, 5, 0)  # 00:00 EST
    assert next_fire("30 2 * * *", NY, after) == utc(2026, 3, 9, 6, 30)  # 02:30 EDT


def test_spring_forward_skips_the_missing_hour_of_an_hourly_cron() -> None:
    # Hourly at :30 has no 02:30 on the gap day. After 01:30 EST (06:30 UTC) it resumes at 03:30
    # EDT.
    after = utc(2026, 3, 8, 6, 30)
    assert next_fire("30 * * * *", NY, after) == utc(2026, 3, 8, 7, 30)  # 03:30 EDT


def test_fall_back_overlap_time_fires_once_at_the_first_instant() -> None:
    # 01:30 occurs at 05:30 UTC (EDT) and at 06:30 UTC (EST). Only the first fires.
    after = utc(2026, 11, 1, 4, 0)  # 00:00 EDT
    assert next_fire("30 1 * * *", NY, after) == utc(2026, 11, 1, 5, 30)
    # After that fire, the second occurrence is not a fire. The next day's 01:30 EST is.
    assert next_fire("30 1 * * *", NY, utc(2026, 11, 1, 5, 30)) == utc(2026, 11, 2, 6, 30)


def test_fall_back_overlap_does_not_refire_on_the_second_occurrence() -> None:
    # Hourly at :30. The 01:30 EDT fire is consumed at 05:30 UTC; the 06:30 UTC repeat is skipped.
    after = utc(2026, 11, 1, 5, 30)
    assert next_fire("30 * * * *", NY, after) == utc(2026, 11, 1, 7, 30)  # 02:30 EST


def test_fall_back_overlap_hourly_top_of_hour_fires_once() -> None:
    # Hourly at :00: 01:00 EDT (05:00 UTC) fires; 01:00 EST (06:00 UTC) does not.
    after = utc(2026, 11, 1, 5, 0)
    assert next_fire("0 * * * *", NY, after) == utc(2026, 11, 1, 7, 0)


def test_a_fire_inside_the_overlap_is_found_from_the_second_occurrence() -> None:
    # Asked from 06:45 UTC (01:45 EST, second occurrence), the next hourly fire is 02:30 EST.
    assert next_fire("30 * * * *", NY, utc(2026, 11, 1, 6, 45)) == utc(2026, 11, 1, 7, 30)


# ---- DST: London (Europe) ------------------------------------------------------------------
# 2026: spring forward Sun 29 Mar, 01:00 GMT -> 02:00 BST.
# Fall back Sun 25 Oct, 02:00 BST -> 01:00 GMT.


def test_london_spring_forward_gap() -> None:
    after = utc(2026, 3, 28, 12, 0)
    assert next_fire("30 1 * * *", LONDON, after) == utc(2026, 3, 30, 0, 30)  # 01:30 BST


def test_london_fall_back_overlap_fires_once() -> None:
    after = utc(2026, 10, 24, 12, 0)
    assert next_fire("30 1 * * *", LONDON, after) == utc(2026, 10, 25, 0, 30)  # 01:30 BST
    assert next_fire("30 1 * * *", LONDON, utc(2026, 10, 25, 0, 30)) == utc(2026, 10, 26, 1, 30)


# ---- minimum interval ----------------------------------------------------------------------


@pytest.mark.parametrize("expression", ["* * * * *", "*/4 * * * *", "0,4 * * * *", "0,1 * * * *"])
def test_gaps_under_five_minutes_are_rejected(expression: str) -> None:
    with pytest.raises(CronError) as info:
        check_schedule(expression, "UTC", min_interval_s=300)
    assert info.value.code == "cron_interval_too_short"


@pytest.mark.parametrize(
    "expression", ["*/5 * * * *", "0 * * * *", "0,5 * * * *", "30 1 * * *", "0 9 * * 1-5"]
)
def test_gaps_of_five_minutes_or_more_are_accepted(expression: str) -> None:
    assert check_schedule(expression, "America/New_York", min_interval_s=300) == NY


def test_five_minute_gap_across_dst_is_accepted() -> None:
    # The fixed reference is 2000-01-01; a daily 01:30 New York cron always clears five minutes.
    assert check_schedule("30 1 * * *", "America/New_York", min_interval_s=300) == NY


def test_check_schedule_reports_invalid_expression_and_timezone() -> None:
    with pytest.raises(CronError) as bad_expr:
        check_schedule("61 * * * *", "UTC", min_interval_s=300)
    assert bad_expr.value.code == "cron_invalid"
    with pytest.raises(CronError) as bad_tz:
        check_schedule("0 9 * * *", "Mars/Olympus", min_interval_s=300)
    assert bad_tz.value.code == "timezone_invalid"


def test_check_schedule_rejects_a_never_firing_expression() -> None:
    with pytest.raises(CronError) as info:
        check_schedule("0 0 30 2 *", "UTC", min_interval_s=300)
    assert info.value.code == "cron_invalid"
