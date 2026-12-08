"""Daily ops digest of SEC filers whose prices EventAlpha doesn't track.

Their filings are ingested but never summarized (summaries cost money and only matter for tickers
with prices). The digest lets an admin decide whether to add one to config/extra_price_symbols.txt.
SEC ingestion covers every listed company, so the digest is capped, largest companies first, and
each ticker is reported once per REPEAT_DAYS.
"""

from __future__ import annotations

import html
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, text

DIGEST_LIMIT = 40
REPEAT_DAYS = 30
DIGEST_HOURS = 20  # at most one digest a day, whichever 15-minute run gets there first
_TICKER_KEY = "eventalpha:untracked-filer:{ticker}"
_DIGEST_KEY = "eventalpha:untracked-filer-digest"


@dataclass(frozen=True)
class UntrackedFiler:
    ticker: str
    name: str | None
    filings: int
    forms: tuple[str, ...]


def untracked_filers(conn: Connection, tracked: Collection[str], since: datetime) -> list[UntrackedFiler]:
    """Tickers on SEC filings published since `since` that name no tracked ticker, largest
    companies first (SEC's size rank), then by number of filings."""
    rows = conn.execute(
        text("""
            SELECT t.ticker, max(u.name) AS name, count(DISTINCT a.id) AS filings,
                   coalesce(array_agg(DISTINCT a.form_type) FILTER (WHERE a.form_type IS NOT NULL), '{}') AS forms
            FROM articles a
            CROSS JOIN LATERAL unnest(a.tickers) AS t(ticker)
            LEFT JOIN ticker_universe u ON u.ticker = t.ticker
            WHERE a.source = 'sec_edgar' AND a.published_at >= :since
              AND NOT (a.tickers && CAST(:tracked AS varchar[]))
            GROUP BY t.ticker
            ORDER BY min(u.size_rank) NULLS LAST, count(DISTINCT a.id) DESC, t.ticker
        """),
        {"since": since, "tracked": sorted(tracked)},
    )
    return [UntrackedFiler(r.ticker, r.name, r.filings, tuple(sorted(r.forms))) for r in rows]


def claim_digest(client, filers: Sequence[UntrackedFiler]) -> tuple[list[UntrackedFiler], int]:
    """(filers to report now, how many more are waiting). The reported ones are marked so they
    are not repeated for REPEAT_DAYS. Nothing is returned when nothing is new or a digest went
    out in the last DIGEST_HOURS. `filers` must be in report order (largest first)."""
    fresh = [f for f in filers if not client.exists(_TICKER_KEY.format(ticker=f.ticker))]
    if not fresh or not client.set(_DIGEST_KEY, "1", nx=True, ex=DIGEST_HOURS * 3600):
        return [], 0
    reported = fresh[:DIGEST_LIMIT]
    for filer in reported:
        client.set(_TICKER_KEY.format(ticker=filer.ticker), "1", ex=REPEAT_DAYS * 24 * 3600)
    return reported, len(fresh) - len(reported)


def release_digest(client, reported: Sequence[UntrackedFiler]) -> None:
    """Undo claim_digest() when the message wasn't delivered, so the next run tries again."""
    client.delete(_DIGEST_KEY, *(_TICKER_KEY.format(ticker=f.ticker) for f in reported))


def format_digest(filers: Sequence[UntrackedFiler], remaining: int, days: int) -> str:
    lines = [f"🆕 <b>SEC filers without price tracking</b> (filed in the last {days} days, largest first)"]
    for filer in filers:
        forms = ", ".join(filer.forms[:4]) + ("…" if len(filer.forms) > 4 else "")
        name = f" {html.escape(filer.name)}" if filer.name else ""
        plural = "filing" if filer.filings == 1 else "filings"
        lines.append(f"• <b>{html.escape(filer.ticker)}</b>{name}: {filer.filings} {plural} ({html.escape(forms)})")
    if remaining:
        lines.append(f"+{remaining} more in later digests.")
    lines.append(
        "Their filings are not summarized. To track one, add it to <code>config/extra_price_symbols.txt</code>."
    )
    return "\n".join(lines)
