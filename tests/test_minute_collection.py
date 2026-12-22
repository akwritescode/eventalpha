"""Minute-bar collection: provider-unknown symbols are skipped and reported, real errors still fail."""

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from eventalpha.marketdata.base import MarketDataError, MinuteBar, UnknownSymbolError
from eventalpha.marketdata.collection import collect_minute_bars, report_unsupported

END = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _collector_logger_enabled(monkeypatch):
    # Alembic's fileConfig (run by the DB tests) disables loggers that already exist.
    monkeypatch.setattr(logging.getLogger("eventalpha.marketdata.collection"), "disabled", False)


class Fake:
    """Provider + storage doubles. `errors` maps symbol -> exception to raise on fetch."""

    def __init__(self, errors=None):
        self.errors = errors or {}
        self.fetched: list[str] = []
        self.stored: dict[str, list] = {}
        self.sleeps: list[float] = []

    def latest(self, symbol):
        return None

    def fetch(self, symbol, start, end):
        self.fetched.append(symbol)
        if symbol in self.errors:
            raise self.errors[symbol]
        return [MinuteBar(symbol, end - timedelta(minutes=1), Decimal(1), Decimal(1))]

    def store(self, symbol, bars):
        self.stored[symbol] = bars
        return len(bars)

    def run(self, symbols):
        return collect_minute_bars(
            symbols,
            latest=self.latest,
            fetch=self.fetch,
            store=self.store,
            end=END,
            sleep=self.sleeps.append,
            clock=lambda: 0.0,
        )


def unknown(symbol):
    body = f"Invalid parameter, {symbol}: symbol not found"
    return UnknownSymbolError(symbol, f"Tradier /markets/timesales: HTTP 400 {body}")


def test_unknown_symbols_are_skipped_named_and_others_collected(caplog):
    fake = Fake({"AKE": unknown("AKE"), "GTXI": unknown("GTXI")})
    with caplog.at_level(logging.WARNING):
        result = fake.run(["AAPL", "AKE", "MSFT", "GTXI"])
    assert fake.fetched == ["AAPL", "AKE", "MSFT", "GTXI"]
    assert set(fake.stored) == {"AAPL", "MSFT"}  # nothing stored (no fake bars) for unknown symbols
    assert result.inserted == 2 and result.failed == []
    assert [s for s, _ in result.unsupported] == ["AKE", "GTXI"]
    assert all("symbol not found" in reason for _, reason in result.unsupported)
    assert result.status == "degraded"
    summary = result.as_dict()
    assert summary["unsupported"] == ["AKE", "GTXI"] and summary["status"] == "degraded"
    assert "AKE" in caplog.text and "GTXI" in caplog.text  # one degraded-coverage warning


def test_complete_batch_is_complete():
    result = Fake().run(["AAPL", "MSFT"])
    assert result.status == "complete" and result.unsupported == [] and result.as_dict()["inserted"] == 2


def test_all_unsupported_batch_is_degraded_not_complete():
    fake = Fake({"AKE": unknown("AKE"), "GTXI": unknown("GTXI")})
    result = fake.run(["AKE", "GTXI"])
    assert result.status == "degraded" and result.inserted == 0 and fake.stored == {}


@pytest.mark.parametrize(
    "error", [MarketDataError("Tradier /markets/timesales: HTTP 400 Invalid parameter, interval"), RuntimeError("db")]
)
def test_real_errors_still_raise_after_the_rest_of_the_batch(error):
    fake = Fake({"AAPL": error, "AKE": unknown("AKE")})
    with pytest.raises(RuntimeError) as err:
        fake.run(["AAPL", "AKE", "MSFT"])
    assert fake.fetched == ["AAPL", "AKE", "MSFT"] and set(fake.stored) == {"MSFT"}
    # Mixed batch: the failure callback forwards this message, so it is the unknown-symbol summary.
    assert str(err.value) == "Minute candle requests failed for: AAPL (provider does not know: AKE)"


def test_rate_pacing_is_unchanged_for_every_symbol():
    fake = Fake({"AKE": unknown("AKE")})
    fake.run(["AAPL", "AKE", "MSFT"])
    assert fake.sleeps == [1.5, 1.5, 1.5]


def test_unknown_symbol_is_matched_by_type_not_by_list():
    # The same symbol with a generic error is a real failure: no hardcoded skip list.
    fake = Fake({"AKE": MarketDataError("Tradier /markets/timesales: HTTP 500")})
    with pytest.raises(RuntimeError, match="AKE"):
        fake.run(["AKE"])


def _degraded():
    return Fake({"AKE": unknown("AKE"), "GTXI": unknown("GTXI")}).run(["AAPL", "AKE", "GTXI"])


def test_report_sends_one_aggregated_ops_alert():
    sent = []
    ok = report_unsupported(
        "settings", _degraded(), "market_move_bars", "run-1", send=lambda s, text, ops: sent.append((text, ops)) or True
    )
    assert ok is True and len(sent) == 1
    text, ops = sent[0]
    assert ops is True and "AKE" in text and "GTXI" in text and "market_move_bars" in text


def test_report_sends_nothing_for_complete_batches():
    sent = []
    assert report_unsupported("s", Fake().run(["AAPL"]), "d", "r", send=lambda *a, **k: sent.append(a)) is None
    assert sent == []


def test_report_failure_is_visible(caplog):
    with caplog.at_level(logging.WARNING):
        ok = report_unsupported("s", _degraded(), "market_move_bars", "run-1", send=lambda *a, **k: False)
    assert ok is False
    assert "not delivered" in caplog.text and "AKE" in caplog.text


def test_report_goes_to_ops_chat_never_the_channel(monkeypatch):
    from eventalpha import alerts

    posts = []

    def post(url, json, timeout):
        posts.append(json)
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(alerts.httpx, "post", post)
    settings = SimpleNamespace(
        telegram_bot_token="t", telegram_chat_id="subscribers", telegram_ops_chat_id="ops", alert_prefix=None
    )
    assert report_unsupported(settings, _degraded(), "market_move_bars", "run-1") is True
    assert [p["chat_id"] for p in posts] == ["ops"]
