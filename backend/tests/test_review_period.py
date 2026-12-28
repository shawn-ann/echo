from datetime import date, datetime, timezone

import pytest

from app.services.review_period import (
    PERIOD_MONTH,
    PERIOD_WEEK,
    VALID_PERIODS,
    normalize_period_start,
    normalize_timezone,
    period_bounds,
    period_end_date,
)


def test_period_constants():
    assert PERIOD_WEEK == "week"
    assert PERIOD_MONTH == "month"
    assert VALID_PERIODS == ("week", "month")


def test_normalize_period_start_week():
    # 2027-01-01 是周五，所在周周一为 2026-12-28
    assert normalize_period_start("week", date(2027, 1, 1)) == date(2026, 12, 28)
    assert normalize_period_start("week", date(2026, 12, 28)) == date(2026, 12, 28)


def test_period_end_date_week():
    assert period_end_date("week", date(2026, 12, 28)) == date(2027, 1, 3)


def test_normalize_period_start_and_end_month():
    start = normalize_period_start("month", date(2026, 2, 15))
    assert start == date(2026, 2, 1)
    assert period_end_date("month", start) == date(2026, 2, 28)


def test_unknown_period_raises():
    with pytest.raises(ValueError):
        normalize_period_start("year", date(2026, 1, 1))
    with pytest.raises(ValueError):
        period_end_date("year", date(2026, 1, 1))


def test_period_bounds_shanghai_week():
    start, end = period_bounds("week", date(2026, 12, 28), "Asia/Shanghai")
    assert start == datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)
    # 一周后的本地午夜
    assert end == datetime(2027, 1, 3, 16, 0, tzinfo=timezone.utc)


def test_period_bounds_dst_berlin_week():
    # 2026-03-29 欧洲夏令时开始，所在周为 03-23 至 03-29，共 167 小时
    start, end = period_bounds("week", date(2026, 3, 23), "Europe/Berlin")
    assert end - start == datetime(2026, 3, 29, 22, 0, tzinfo=timezone.utc) - datetime(
        2026, 3, 22, 23, 0, tzinfo=timezone.utc
    )
    assert (end - start).total_seconds() == 167 * 3600


def test_period_bounds_month():
    start, end = period_bounds("month", date(2026, 2, 1), "UTC")
    assert start == datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc)
    assert end == datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)


def test_normalize_timezone():
    assert normalize_timezone("Bad/Zone") == "Asia/Shanghai"
    assert normalize_timezone("") == "Asia/Shanghai"
    assert normalize_timezone(None) == "Asia/Shanghai"
    assert normalize_timezone(" UTC ") == "UTC"
    assert normalize_timezone("Asia/Shanghai") == "Asia/Shanghai"
