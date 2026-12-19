import calendar
from datetime import date

from app.sync import trading_day


class _FakeCalendarStore:
    def __init__(self) -> None:
        self.months: dict[str, tuple] = {}

    def load(self, month: str):
        entry = self.months.get(month)
        if entry is None:
            return None, None
        return entry

    def save(self, month: str, fetched_at, days) -> None:
        self.months[month] = (fetched_at, days)


def _month_days(month: str, trading_days: set[str]) -> dict[str, bool]:
    year, month_number = (int(part) for part in month.split("-"))
    _, last_day = calendar.monthrange(year, month_number)
    return {
        date(year, month_number, day).isoformat(): date(
            year, month_number, day
        ).isoformat() in trading_days
        for day in range(1, last_day + 1)
    }


def _install_calendar(monkeypatch, calendars):
    calls: list[str] = []

    def fake_fetch(month: str):
        calls.append(month)
        return calendars.get(month)

    monkeypatch.setattr(trading_day, "fetch_month_calendar", fake_fetch)
    return calls


def test_daily_rule_requires_trading_day(monkeypatch) -> None:
    _install_calendar(
        monkeypatch,
        {"2026-12": _month_days("2026-12", {"2026-12-18"})},
    )
    store = _FakeCalendarStore()

    allowed, message = trading_day.scheduled_run_allowed(
        "daily", date(2026, 12, 18), store=store
    )
    assert allowed is True
    assert "交易日" in message

    allowed, message = trading_day.scheduled_run_allowed(
        "daily", date(2026, 12, 19), store=store
    )
    assert allowed is False
    assert "非交易日" in message


def test_week_first_rule_waits_for_first_trading_day(monkeypatch) -> None:
    _install_calendar(
        monkeypatch,
        {
            "2026-12": _month_days(
                "2026-12", {"2026-12-15", "2026-12-16"}
            )
        },
    )
    store = _FakeCalendarStore()

    assert trading_day.scheduled_run_allowed(
        "week-first", date(2026, 12, 14), store=store
    )[0] is False
    assert trading_day.scheduled_run_allowed(
        "week-first", date(2026, 12, 15), store=store
    )[0] is True
    assert trading_day.scheduled_run_allowed(
        "week-first", date(2026, 12, 16), store=store
    )[0] is False
    assert trading_day.scheduled_run_allowed(
        "week-first", date(2026, 12, 17), store=store
    )[0] is False


def test_month_first_rule_waits_for_first_trading_day(monkeypatch) -> None:
    _install_calendar(
        monkeypatch,
        {
            "2026-12": _month_days(
                "2026-12", {"2026-12-02", "2026-12-03"}
            )
        },
    )
    store = _FakeCalendarStore()

    assert trading_day.scheduled_run_allowed(
        "month-first", date(2026, 12, 1), store=store
    )[0] is False
    assert trading_day.scheduled_run_allowed(
        "month-first", date(2026, 12, 2), store=store
    )[0] is True
    assert trading_day.scheduled_run_allowed(
        "month-first", date(2026, 12, 3), store=store
    )[0] is False


def test_month_first_rule_handles_weekend_month_start(monkeypatch) -> None:
    _install_calendar(
        monkeypatch,
        {"2026-11": _month_days("2026-11", {"2026-11-02"})},
    )
    store = _FakeCalendarStore()

    # 2026-11-01 is a Sunday; the task runs on the first trading day.
    assert trading_day.scheduled_run_allowed(
        "month-first", date(2026, 11, 2), store=store
    )[0] is True


def test_missing_calendar_fails_open(monkeypatch) -> None:
    _install_calendar(monkeypatch, {})
    store = _FakeCalendarStore()

    allowed, message = trading_day.scheduled_run_allowed(
        "daily", date(2026, 12, 18), store=store
    )
    assert allowed is True
    assert "保守" in message
    assert store.months == {}


def test_calendar_cache_avoids_repeated_requests(monkeypatch) -> None:
    calls = _install_calendar(
        monkeypatch,
        {"2026-12": _month_days("2026-12", {"2026-12-18"})},
    )
    store = _FakeCalendarStore()

    assert trading_day.scheduled_run_allowed(
        "daily", date(2026, 12, 18), store=store
    )[0] is True
    assert trading_day.scheduled_run_allowed(
        "daily", date(2026, 12, 18), store=store
    )[0] is True
    assert calls == ["2026-12"]
