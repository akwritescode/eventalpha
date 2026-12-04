"""Minute-candle coverage for index members, benchmark ETFs, and extra symbols."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine

from eventalpha.index_members import load_snapshot, sync_members

BENCHMARKS = {"SPY", "QQQ", "SMH", "DIA"}
# Keep aligned with the sector ETFs in the move-explanation API.
SECTOR_ETFS = {"XLC", "XLY", "XLP", "XLE", "XLF", "XLV", "XLI", "XLB", "XLRE", "XLK", "XLU", "SMH", "IGV"}


def collection_symbols(engine: Engine, snapshot: Path) -> list[str]:
    """Mirror the reviewed snapshot into `index_members` and add configured price symbols."""
    members = load_snapshot(snapshot)
    try:
        extra_lines = snapshot.with_name("extra_price_symbols.txt").read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        extra_lines = []
    extra_symbols = {symbol.strip().upper() for line in extra_lines if (symbol := line.partition("#")[0]).strip()}
    sync_members(engine, members)
    return sorted(set(members.all_symbols()) | BENCHMARKS | SECTOR_ETFS | extra_symbols)
