import json
from datetime import UTC, date, datetime

import pytest

from eventalpha.marketdata.iwm import holdings_issue, load_holdings, parse_holdings

HEADER = 'Fund Holdings as of,"Dec 09, 2026"\n\nTicker,Asset Class,Exchange\n'


def test_parse_holdings_normalizes_share_classes_and_ignores_nonlisted_positions():
    equities = "".join(f"A{i},Equity,NYSE\n" for i in range(1800))
    snapshot = parse_holdings(
        HEADER + equities + "MOG A,Equity,NYSE\nP5N994,Equity,Non-Nms Quotation Service (Nnqs)\n"
        "USD,Cash,-\n\nPublisher disclaimer\n"
    )
    assert snapshot.as_of == datetime(2026, 12, 9, tzinfo=UTC)
    assert len(snapshot.all_symbols()) == 1801
    assert "MOG-A" in snapshot.all_symbols()
    assert {"USD", "P5N994"}.isdisjoint(snapshot.all_symbols())


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ("Ticker,Asset Class,Exchange\n", "holdings date"),
        (HEADER.replace("Exchange", "Venue"), "required columns"),
        (HEADER + "MOG A,Equity\n", "malformed row at line 4"),
    ],
)
def test_parse_holdings_rejects_malformed_files(content, error):
    with pytest.raises(ValueError, match=error):
        parse_holdings(content)


def test_load_holdings_uses_observation_time_and_watchdog_uses_holdings_date(tmp_path):
    core_snapshot = tmp_path / "index_members.json"
    assert load_holdings(core_snapshot) is None
    assert holdings_issue(core_snapshot, date(2026, 12, 10)) == "config/iwm_holdings.json (missing)"

    path = tmp_path / "iwm_holdings.json"
    path.write_text(
        json.dumps(
            {
                "as_of": "2026-12-09T00:00:00+00:00",
                "observed_at": "2026-12-10T16:18:10+00:00",
                "symbols": [f"A{i}" for i in range(1800)],
            }
        )
    )
    snapshot = load_holdings(core_snapshot)
    assert snapshot is not None
    assert snapshot.as_of == datetime(2026, 12, 10, 16, 18, 10, tzinfo=UTC)
    assert holdings_issue(core_snapshot, date(2026, 12, 19)) is None
    assert holdings_issue(core_snapshot, date(2026, 12, 20)) == "config/iwm_holdings.json (as of 2026-12-09, 11 days)"

    path.write_text("{}")
    assert holdings_issue(core_snapshot, date(2026, 12, 20)) == "config/iwm_holdings.json (invalid)"
