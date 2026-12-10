"""Minute-candle coverage for index members, benchmark ETFs, and extra symbols."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine

from eventalpha.index_members import load_snapshot, sync_members
from eventalpha.marketdata.iwm import load_holdings

BENCHMARKS = {"SPY", "QQQ", "SMH", "DIA", "IWM"}
# Keep aligned with the sector ETFs in the move-explanation API.
SECTOR_ETFS = {"XLC", "XLY", "XLP", "XLE", "XLF", "XLV", "XLI", "XLB", "XLRE", "XLK", "XLU", "SMH", "IGV"}


def price_symbols(snapshot: Path) -> list[str]:
    """Every symbol with minute prices: index members, benchmark and sector ETFs, and the extra
    symbols in config/extra_price_symbols.txt (new listings added by hand)."""
    try:
        extra_lines = snapshot.with_name("extra_price_symbols.txt").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        extra_lines = []
    extra_symbols = {symbol.strip().upper() for line in extra_lines if (symbol := line.partition("#")[0]).strip()}
    return sorted(set(load_snapshot(snapshot).all_symbols()) | BENCHMARKS | SECTOR_ETFS | extra_symbols)


def tracked_price_symbols(snapshot: Path) -> list[str]:
    """All price-tracked symbols, including those collected on a rotating schedule."""
    iwm = load_holdings(snapshot)
    return sorted(set(price_symbols(snapshot)) | (set(iwm.all_symbols()) if iwm is not None else set()))


def collection_symbols(
    engine: Engine, snapshot: Path, *, slot: int | None = None, include_base: bool = True
) -> list[str]:
    """Mirror membership and rotate small-cap-only tickers across eight quarter-hour slots."""
    iwm = load_holdings(snapshot)
    sync_members(engine, load_snapshot(snapshot), iwm=iwm)
    base = price_symbols(snapshot)
    extra = sorted(set(iwm.all_symbols()) - set(base)) if iwm is not None else []
    return sorted((base if include_base else []) + (extra if slot is None else extra[slot % 8 :: 8]))
