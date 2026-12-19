from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

import httpx

from app.database import get_session_factory
from app.database_models import TradingCalendarMonth

ASIA_SHANGHAI = ZoneInfo("Asia/Shanghai")
SZSE_CALENDAR_URL = (
    "https://www.szse.cn/api/report/exchange/onepersistenthour/monthList"
)
CACHE_TTL_DAYS = 7
RULES = ("daily", "week-first", "month-first")


class TradingCalendarStore(Protocol):
    def load(
        self, month: str
    ) -> tuple[datetime | None, dict[str, bool] | None]: ...

    def save(
        self, month: str, fetched_at: datetime, days: dict[str, bool]
    ) -> None: ...


class DatabaseTradingCalendarStore:
    def load(
        self, month: str
    ) -> tuple[datetime | None, dict[str, bool] | None]:
        with get_session_factory()() as session:
            row = session.get(TradingCalendarMonth, month)
            if row is None:
                return None, None
            raw_days = row.days if isinstance(row.days, dict) else {}
            days = {
                day: value
                for day, value in raw_days.items()
                if isinstance(day, str) and isinstance(value, bool)
            }
            return row.fetched_at, days or None

    def save(
        self, month: str, fetched_at: datetime, days: dict[str, bool]
    ) -> None:
        with get_session_factory()() as session:
            row = session.get(TradingCalendarMonth, month)
            if row is None:
                session.add(
                    TradingCalendarMonth(
                        month=month, fetched_at=fetched_at, days=days
                    )
                )
            else:
                row.fetched_at = fetched_at
                row.days = days
            session.commit()


def _cache_is_fresh(fetched_at: datetime | None) -> bool:
    if fetched_at is None:
        return False
    fetched_date = fetched_at.astimezone(ASIA_SHANGHAI).date()
    return (
        datetime.now(ASIA_SHANGHAI).date() - fetched_date
    ).days < CACHE_TTL_DAYS


def fetch_month_calendar(month: str) -> dict[str, bool] | None:
    """Return {YYYY-MM-DD: is_trading_day} from the SZSE calendar API."""
    try:
        with httpx.Client(
            trust_env=False,
            timeout=15,
            headers={"User-Agent": "investment-journal/0.1"},
        ) as client:
            response = client.get(
                SZSE_CALENDAR_URL, params={"month": month}
            )
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return None
    days: dict[str, bool] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        day = row.get("jyrq")
        if isinstance(day, str):
            days[day] = str(row.get("jybz")) == "1"
    # An empty month means the exchange has not published that year yet.
    return days or None


def scheduled_run_allowed(
    rule: str,
    today: date,
    *,
    store: TradingCalendarStore | None = None,
) -> tuple[bool, str]:
    if rule not in RULES:
        raise ValueError(f"unknown schedule rule: {rule}")
    calendar_store = store or DatabaseTradingCalendarStore()
    loaded_months: dict[str, dict[str, bool] | None] = {}

    def month_days(month: str) -> dict[str, bool] | None:
        if month in loaded_months:
            return loaded_months[month]
        fetched_at: datetime | None = None
        cached: dict[str, bool] | None = None
        try:
            loaded = calendar_store.load(month)
            if loaded is not None:
                fetched_at, cached = loaded
        except Exception:
            fetched_at, cached = None, None
        if cached is not None and _cache_is_fresh(fetched_at):
            loaded_months[month] = cached
            return cached
        fetched = fetch_month_calendar(month)
        if fetched:
            try:
                calendar_store.save(
                    month, datetime.now(ASIA_SHANGHAI), fetched
                )
            except Exception:
                pass
            loaded_months[month] = fetched
            return fetched
        # Keep using stale data when today's refresh failed.
        loaded_months[month] = cached
        return cached

    def day_status(day: date) -> bool | None:
        days = month_days(day.strftime("%Y-%m"))
        if days is None:
            return None
        return days.get(day.isoformat())

    today_status = day_status(today)
    if rule == "daily":
        if today_status is True:
            return True, "交易日，执行"
        if today_status is False:
            return False, "非交易日，跳过"
        return True, "交易日历不可用，按保守策略执行"
    if today_status is False:
        return False, "非交易日，跳过"
    if today_status is None:
        return True, "交易日历不可用，按保守策略执行"
    if rule == "week-first":
        period_start = today - timedelta(days=today.weekday())
        period_label = "本周"
    else:
        period_start = today.replace(day=1)
        period_label = "本月"
    unknown_day: date | None = None
    cursor = period_start
    while cursor < today:
        status = day_status(cursor)
        if status is True:
            return False, f"{cursor.isoformat()} 已是交易日，{period_label}任务已执行，跳过"
        if status is None and unknown_day is None:
            unknown_day = cursor
        cursor += timedelta(days=1)
    if unknown_day is not None:
        return True, f"{unknown_day.isoformat()} 交易日历不可用，按保守策略执行"
    return True, f"{period_label}首个交易日，执行"


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check whether a scheduled sync should run today"
    )
    parser.add_argument(
        "--rule",
        choices=RULES,
        required=True,
        help="daily: every trading day; week-first/month-first: first trading day of the period",
    )
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        help="override today's date (YYYY-MM-DD)",
    )
    args = parser.parse_args()
    today = args.today or datetime.now(ASIA_SHANGHAI).date()
    allowed, message = scheduled_run_allowed(args.rule, today)
    print(f"{today.isoformat()} {args.rule}: {message}")
    raise SystemExit(0 if allowed else 1)


if __name__ == "__main__":
    main()
