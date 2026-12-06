from datetime import UTC, date, datetime, timedelta

import pytest

from app import exchange_rates
from app.exchange_rates import ExchangeRateUnavailableError, get_usd_cny_rate, parse_cfets_usd_cny_rate
from app.models import UsdCnyRate


def test_parse_cfets_usd_cny_rate_uses_usd_cny_midpoint() -> None:
    rate = parse_cfets_usd_cny_rate({
        "data": {"lastDate": "2026-11-10 9:15"},
        "records": [
            {"vrtEName": "EUR/CNY", "price": "7.5071"},
            {"vrtEName": "USD/CNY", "price": "6.7167"},
        ],
    })
    assert rate.rate == 6.7167
    assert rate.rate_date == date(2026, 11, 10)
    assert rate.source == "CFETS"


@pytest.mark.parametrize("price", ["0", "NaN", "bad"])
def test_parse_cfets_usd_cny_rate_rejects_invalid_price(price: str) -> None:
    with pytest.raises(ExchangeRateUnavailableError):
        parse_cfets_usd_cny_rate({
            "data": {"lastDate": "2026-11-10 9:15"},
            "records": [{"vrtEName": "USD/CNY", "price": price}],
        })


def test_usd_cny_rate_reuses_a_successful_fetch_for_24_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    cached = UsdCnyRate(rate=6.8, rate_date=datetime.now(UTC).date(), source="CFETS")
    monkeypatch.setattr(exchange_rates, "_cached_rate", cached)
    monkeypatch.setattr(exchange_rates, "_cached_at", datetime.now(UTC) - timedelta(hours=23))
    monkeypatch.setattr(exchange_rates.httpx, "get", lambda *args, **kwargs: pytest.fail("rate was fetched again"))

    assert get_usd_cny_rate() is cached


def test_usd_cny_rate_refreshes_after_24_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    cached = UsdCnyRate(rate=6.8, rate_date=datetime.now(UTC).date(), source="CFETS")
    monkeypatch.setattr(exchange_rates, "_cached_rate", cached)
    monkeypatch.setattr(exchange_rates, "_cached_at", datetime.now(UTC) - timedelta(hours=25))

    class Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "data": {"lastDate": datetime.now(UTC).date().isoformat()},
                "records": [{"vrtEName": "USD/CNY", "price": "6.9"}],
            }

    monkeypatch.setattr(exchange_rates.httpx, "get", lambda *args, **kwargs: Response())
    assert get_usd_cny_rate().rate == 6.9
