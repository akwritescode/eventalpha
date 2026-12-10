"""Reviewed IWM equity holdings used as a proxy for the Russell 2000."""

import csv
import json
from datetime import UTC, date, datetime
from pathlib import Path

from eventalpha.index_members import SYMBOL, Snapshot

SOURCE = "https://www.ishares.com/us/products/239710/ishares-russell-2000-etf/latest-holdings.csv"
UNLISTED = {"NO MARKET (E.G. UNLISTED)", "NON-NMS QUOTATION SERVICE (NNQS)"}
FILENAME = "iwm_holdings.json"


def parse_holdings(content: str) -> Snapshot:
    rows = csv.reader(content.lstrip("\ufeff").splitlines())
    as_of = next((row[1] for row in rows if len(row) >= 2 and row[0] == "Fund Holdings as of"), None)
    if as_of is None:
        raise ValueError("IWM holdings CSV is missing its holdings date")
    header = next((row for row in rows if row and row[0] == "Ticker"), None)
    if header is None or not {"Ticker", "Asset Class", "Exchange"}.issubset(header):
        raise ValueError("IWM holdings CSV is missing required columns")
    symbols = set()
    for row in rows:
        if not any(row):
            break  # iShares separates holdings from the disclosures below with a blank row.
        if len(row) != len(header):
            raise ValueError(f"IWM holdings CSV has a malformed row at line {rows.line_num}")
        holding = dict(zip(header, row, strict=True))
        if holding.get("Asset Class") != "Equity" or holding.get("Exchange", "").upper() in UNLISTED:
            continue
        ticker = holding["Ticker"].strip().upper().replace(" ", "-").replace(".", "-").replace("/", "-")
        if ticker == "-":
            continue
        symbols.add(ticker)
    return _snapshot(datetime.strptime(as_of, "%b %d, %Y").replace(tzinfo=UTC), symbols)


def load_holdings(path: Path) -> Snapshot | None:
    loaded = _load_file(path)
    return loaded[1] if loaded is not None else None


def holdings_issue(path: Path, today: date) -> str | None:
    """Report a missing, invalid, or overdue snapshot without stopping the watchdog."""
    name = f"config/{FILENAME}"
    try:
        loaded = _load_file(path)
    except (OSError, KeyError, TypeError, ValueError):
        return f"{name} (invalid)"
    if loaded is None:
        return f"{name} (missing)"
    as_of, _ = loaded
    age = (today - as_of).days
    return f"{name} (as of {as_of.isoformat()}, {age} days)" if age > 10 else None


def _load_file(path: Path) -> tuple[date, Snapshot] | None:
    try:
        data = json.loads(path.with_name(FILENAME).read_text())
    except FileNotFoundError:
        return None
    as_of = datetime.fromisoformat(data["as_of"]).date()
    # Point-in-time queries need the download time. The provider's date describes the holdings.
    observed_at = datetime.fromisoformat(data["observed_at"])
    if as_of > observed_at.date():
        raise ValueError("IWM holdings date is later than the download date")
    return as_of, _snapshot(observed_at, set(data["symbols"]))


def _snapshot(as_of: datetime, symbols: set[str]) -> Snapshot:
    if as_of.utcoffset() is None or not 1800 <= len(symbols) <= 2100 or any(not SYMBOL.fullmatch(s) for s in symbols):
        raise ValueError(f"Invalid IWM holdings snapshot ({len(symbols)} symbols)")
    return Snapshot(as_of, {"iwm": tuple(sorted(symbols))}, {"iwm": SOURCE})
