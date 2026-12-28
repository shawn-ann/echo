"""周期复盘的时间工具。"""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PERIOD_WEEK: str = "week"
PERIOD_MONTH: str = "month"
VALID_PERIODS = ("week", "month")

DEFAULT_TIMEZONE = "Asia/Shanghai"


def normalize_timezone(tz_name: str | None) -> str:
    """校验 IANA 时区名；非法或空值回落到 Asia/Shanghai。"""
    if tz_name is None:
        return DEFAULT_TIMEZONE
    name = tz_name.strip()
    if not name:
        return DEFAULT_TIMEZONE
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return DEFAULT_TIMEZONE
    return name


def normalize_period_start(period: str, day: date) -> date:
    if period == PERIOD_WEEK:
        return day - timedelta(days=day.weekday())
    if period == PERIOD_MONTH:
        return day.replace(day=1)
    raise ValueError(f"未知周期类型: {period}")


def period_end_date(period: str, period_start: date) -> date:
    if period == PERIOD_WEEK:
        return period_start + timedelta(days=6)
    if period == PERIOD_MONTH:
        if period_start.month == 12:
            next_month = date(period_start.year + 1, 1, 1)
        else:
            next_month = date(period_start.year, period_start.month + 1, 1)
        return next_month - timedelta(days=1)
    raise ValueError(f"未知周期类型: {period}")


def period_bounds(
    period: str, period_start: date, tz_name: str
) -> tuple[datetime, datetime]:
    """返回 UTC 半开区间 [本地周期起始零点, 周期结束后一天的本地零点)。"""
    tz = ZoneInfo(normalize_timezone(tz_name))
    end = period_end_date(period, period_start)
    start_dt = datetime.combine(period_start, time.min, tzinfo=tz).astimezone(timezone.utc)
    end_dt = datetime.combine(end + timedelta(days=1), time.min, tzinfo=tz).astimezone(
        timezone.utc
    )
    return start_dt, end_dt
