"""Minute-bar collection for one batch of symbols, kept free of Airflow so it can be tested.

A symbol the provider explicitly does not know (UnknownSymbolError) is skipped and reported:
retrying can't fix it, and failing the batch would re-fetch every other symbol three times.
Any other error still fails the batch once the rest has been collected, so Airflow retries it.

Mixed batch (unknown symbols plus a real error): the RuntimeError is raised after the whole batch
and its message names both the failed and the provider-unknown symbols. The task's failure
callback forwards that message to the ops chat, so that alert is the unknown-symbol summary;
no separate warning per retry and no 'degraded' XCom is returned, because the task did fail.
"""

from __future__ import annotations

import html
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from eventalpha.marketdata.base import MinuteBar, UnknownSymbolError

log = logging.getLogger(__name__)

# Two workers, each <=40 symbol requests/minute, leaving headroom for the existing
# quote/signal jobs sharing the brokerage key.
PACE_SECONDS = 1.5


@dataclass
class MinuteCollection:
    symbols: int
    inserted: int = 0
    unsupported: list[tuple[str, str]] = field(default_factory=list)  # (symbol, provider reason)
    failed: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        """'degraded' when coverage is missing for some symbols; never 'complete' then."""
        return "degraded" if self.unsupported else "complete"

    def as_dict(self) -> dict[str, Any]:
        return {
            "symbols": self.symbols,
            "inserted": self.inserted,
            "status": self.status,
            "unsupported": [symbol for symbol, _ in self.unsupported],
        }


def collect_minute_bars(
    symbols: Sequence[str],
    *,
    latest: Callable[[str], datetime | None],
    fetch: Callable[[str, datetime, datetime], list[MinuteBar]],
    store: Callable[[str, list[MinuteBar]], int],
    end: datetime,
    lookback: timedelta = timedelta(days=8),
    sleep: Callable[[float], Any] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> MinuteCollection:
    floor = end - lookback
    result = MinuteCollection(symbols=len(symbols))
    for symbol in symbols:
        began = clock()
        try:
            last = latest(symbol)
            # Recheck recent bars for holes, without re-fetching a whole day per ticker.
            start = max(floor, last - timedelta(hours=1)) if last else floor
            result.inserted += store(symbol, fetch(symbol, start, end))
        except UnknownSymbolError as exc:
            result.unsupported.append((symbol, str(exc)))
        except Exception:
            # Isolate malformed replies and database failures to this symbol.
            log.exception("Minute candle collection failed for %s", symbol)
            result.failed.append(symbol)
        finally:
            sleep(max(0, PACE_SECONDS - (clock() - began)))
    unsupported = ", ".join(symbol for symbol, _ in result.unsupported)
    if unsupported:
        log.warning("Degraded minute coverage: provider does not know %s", unsupported)
    if result.failed:
        extra = f" (provider does not know: {unsupported})" if unsupported else ""
        raise RuntimeError(f"Minute candle requests failed for: {', '.join(result.failed)}{extra}")
    return result


def format_unsupported(result: MinuteCollection, dag_id: str, run_id: str) -> str:
    names = ", ".join(symbol for symbol, _ in result.unsupported)
    return (
        f"🟠 <b>{html.escape(dag_id)}</b> · missing minute coverage\n"
        f"run: <code>{html.escape(run_id)}</code>\n"
        f"{len(result.unsupported)}/{result.symbols} symbols unknown to the provider, skipped: {html.escape(names)}"
    )


def report_unsupported(settings, result: MinuteCollection, dag_id: str, run_id: str, send=None) -> bool | None:
    """One ops-chat warning per batch naming every skipped symbol. None when there is nothing to
    report; otherwise whether the alert was delivered (a failed delivery is logged, not hidden)."""
    if not result.unsupported:
        return None
    if send is None:
        from eventalpha.alerts import send_telegram as send
    text = format_unsupported(result, dag_id, run_id)
    delivered = bool(send(settings, text, ops=True))
    if not delivered:
        log.warning("Missing-coverage alert not delivered to the ops chat: %s", text)
    return delivered
