from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import yaml


def normalize_cik(cik: object) -> str | None:
    """SEC CIKs without leading zeros ("0000320193" → "320193"); None if missing or not numeric."""
    if cik is None:
        return None
    s = str(cik).strip()
    if not s.isdigit():
        return None
    return s.lstrip("0") or None


def normalize_ticker(ticker: object) -> str:
    """Upper case, share classes spelled as in SEC's ticker list (BRK.B, BRK/B → BRK-B)."""
    return str(ticker).strip().upper().replace("/", "-").replace(".", "-")


@dataclass(frozen=True)
class Company:
    name: str
    cik: str
    tickers: tuple[str, ...]
    weight: float  # approximate % of the selected universe's combined cap


@dataclass(frozen=True)
class Universe:
    as_of: str
    companies: tuple[Company, ...]
    context_symbols: dict[str, str]
    # Optional, independently validated share (0..1] of the full S&P 500 cap held by the selected
    # companies. None (the default) means unknown: never assumed.
    full_index_cap_share: float | None = None
    weight_basis: str | None = field(default=None)

    def by_cik(self) -> dict[str, Company]:
        return {c.cik: c for c in self.companies}

    def by_ticker(self) -> dict[str, Company]:
        return {t: c for c in self.companies for t in c.tickers}

    def tickers(self) -> list[str]:
        return sorted({normalize_ticker(t) for c in self.companies for t in c.tickers})


def tradier_symbol(sec_ticker: str) -> str:
    """SEC spells share classes with a hyphen (BRK-B); Tradier uses a slash (BRK/B)."""
    return sec_ticker.replace("-", "/").replace(".", "/")


def sec_ticker(tradier: str) -> str:
    return tradier.replace("/", "-").replace(".", "-")


def _share(v: object) -> float | None:
    try:
        x = float(v)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and 0 < x <= 1 else None


def load_universe(path: Path) -> Universe:
    data = yaml.safe_load(path.read_text())
    companies = tuple(
        Company(
            c["name"],
            normalize_cik(c["cik"]) or str(c["cik"]),
            tuple(normalize_ticker(t) for t in c["tickers"]),
            float(c["weight"]),
        )
        for c in data["companies"]
    )
    raw_share = data.get("full_index_cap_share")
    return Universe(
        str(data["as_of"]),
        companies,
        dict(data.get("context_symbols", {})),
        full_index_cap_share=_share(raw_share) if raw_share is not None else None,
        weight_basis=data.get("weight_basis"),
    )
