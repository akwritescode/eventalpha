from pathlib import Path

import fakeredis

from eventalpha.marketdata import universe
from eventalpha.sec.untracked import (
    DIGEST_LIMIT,
    UntrackedFiler,
    claim_digest,
    format_digest,
    release_digest,
)


def filers(n: int) -> list[UntrackedFiler]:
    return [UntrackedFiler(f"T{i}", f"Company {i}", 1, ("8-K",)) for i in range(n)]


def test_price_symbols_are_index_members_etfs_and_configured_extras_without_touching_the_db():
    symbols = set(universe.price_symbols(Path("config/index_members.json")))
    assert {"AAPL", "BRK-B", "SPY", "XLK", "CBRS"} <= symbols


def test_one_capped_digest_a_day_and_each_ticker_once_per_repeat_window():
    r = fakeredis.FakeRedis(decode_responses=True)
    everyone = filers(DIGEST_LIMIT + 5)
    reported, remaining = claim_digest(r, everyone)
    assert reported == everyone[:DIGEST_LIMIT] and remaining == 5
    assert claim_digest(r, everyone) == ([], 0)  # a digest already went out today

    r.delete("eventalpha:untracked-filer-digest")  # the next day
    reported, remaining = claim_digest(r, everyone)
    assert reported == everyone[DIGEST_LIMIT:] and remaining == 0  # never repeats a reported ticker


def test_nothing_new_sends_nothing_and_keeps_the_day_open():
    r = fakeredis.FakeRedis(decode_responses=True)
    assert claim_digest(r, []) == ([], 0)
    assert claim_digest(r, filers(1))[0] == filers(1)  # the empty run didn't use up the day


def test_an_undelivered_digest_is_retried():
    r = fakeredis.FakeRedis(decode_responses=True)
    reported, _ = claim_digest(r, filers(3))
    release_digest(r, reported)
    assert claim_digest(r, filers(3))[0] == filers(3)


def test_digest_lists_tickers_and_how_to_track_them():
    text = format_digest(
        [UntrackedFiler("NEWCO", "New & Co", 2, ("10-Q", "8-K")), UntrackedFiler("ODD", None, 1, ("S-1",))], 3, 30
    )
    assert "<b>NEWCO</b> New &amp; Co: 2 filings (10-Q, 8-K)" in text
    assert "<b>ODD</b>: 1 filing (S-1)" in text
    assert "+3 more in later digests." in text
    assert "config/extra_price_symbols.txt" in text
