"""Signal scoring with the warehouse reads replaced by fixed inputs: the arithmetic, the
filters and the coverage rules, independent of Postgres."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from eventalpha.signals import build, inputs, render
from eventalpha.signals.universe import Company, Universe

NOW = datetime(2026, 11, 13, 21, 45, tzinfo=UTC)
START = datetime(2026, 11, 12, 21, 0, tzinfo=UTC)
NVDA = Company("NVIDIA", "1045810", ("NVDA",), 7.5)
AAPL = Company("Apple", "320193", ("AAPL",), 6.5)
UNIVERSE = Universe(as_of="2026-11-14", companies=(NVDA, AAPL), context_symbols={})
TOTAL = 14.0


def scored(
    id_: int,
    cik: str | None,
    tickers: list[str],
    score: float,
    materiality: float,
    specific: float = 0.95,
    *,
    title: str | None = None,
    url: str | None = None,
    published: datetime = NOW,
):
    return inputs.ScoredArticle(
        id=id_,
        title=title or f"Item {id_}",
        url=url or f"https://example.com/{id_}",
        source="sec_edgar",
        form_type="8-K",
        cik=cik,
        tickers=tickers,
        published_at=published,
        sentiment="bullish" if score > 0 else "bearish" if score < 0 else "neutral",
        sentiment_score=score,
        materiality=materiality,
        company_specific=specific,
    )


@pytest.fixture
def warehouse(monkeypatch):
    """Patch every warehouse read; tests set `articles`, `unscored`, `earnings` and `insider`."""
    state: dict = {"articles": [], "unscored": 0, "earnings": [], "insider": [], "earnings_calls": []}
    monkeypatch.setattr(inputs, "scored_articles", lambda e, s, n: state["articles"])
    monkeypatch.setattr(inputs, "unscored_count", lambda e, s, n: state["unscored"])

    def earnings_on(engine, day, tickers=None):
        state["earnings_calls"].append(tickers)
        return [e for e in state["earnings"] if tickers is None or e["ticker"] in tickers]

    monkeypatch.setattr(inputs, "earnings_on", earnings_on)
    monkeypatch.setattr(inputs, "insider_buys", lambda *a, **k: state["insider"])
    for name in ("econ_events_on", "cpi_surprises", "latest_nowcast"):
        monkeypatch.setattr(inputs, name, lambda *a, **k: [])
    monkeypatch.setattr(inputs, "snapshot", lambda *a, **k: {})
    monkeypatch.setattr(inputs, "freshness", lambda e: {})
    return state


def overnight(universe: Universe = UNIVERSE) -> build.Signal:
    return build.build_spx_overnight(None, universe, date(2026, 11, 13), START, NOW, None)


def premarket(universe: Universe = UNIVERSE) -> build.Signal:
    return build.build_premarket(None, universe, date(2026, 11, 13), START, NOW)


def test_weighted_mean_clip_and_json_helpers():
    assert build._weighted([(1.0, 1.0), (-1.0, 3.0)]) == -0.5
    assert build._weighted([(1.0, 0.0)]) is None
    assert build._clip(1.7) == 1.0 and build._clip(-3) == -1.0
    assert build._json({"d": date(2026, 11, 13), "x": [Decimal("1.5")]}) == {"d": "2026-11-13", "x": [1.5]}


# ---------- shared issuer engine ----------


def test_pressure_divides_by_all_selected_weight_and_confidence_is_covered_cap_share(warehouse):
    warehouse["articles"] = [
        scored(1, "1045810", ["NVDA"], 0.8, 3.0),
        scored(2, "1045810", ["NVDA"], -0.4, 1.5),  # same issuer: materiality-weighted mean
        scored(3, None, ["SMOL"], -0.9, 3.0),  # outside the selected universe: ignored
        scored(4, None, ["NOISE"], 0.9, 3.0, specific=0.2),  # not company-specific: ignored
    ]
    sig = overnight()
    nvda_tone = (0.8 * 3.0 + -0.4 * 1.5) / 4.5
    assert sig.score == pytest.approx(7.5 * nvda_tone / TOTAL)
    assert sig.confidence == pytest.approx(round(7.5 / TOTAL, 4))
    p = sig.payload
    assert p["methodology_version"] == "spx_issuer_v2"
    assert p["components"]["observed_news_tone"] == pytest.approx(round(nvda_tone, 4))
    assert p["components"]["news_pressure"] == pytest.approx(round(7.5 * nvda_tone / TOTAL, 4))
    assert p["coverage"]["covered_issuers"] == 1 and p["coverage"]["selected_issuers"] == 2
    assert p["coverage"]["full_index_coverage"] is None
    assert [s["title"] for s in p["issuers"][0]["stories"]] == ["Item 1", "Item 2"]
    assert "breadth" not in p["components"]


def test_morning_and_evening_use_the_same_engine(warehouse):
    warehouse["articles"] = [
        scored(1, "1045810", ["NVDA"], 0.6, 2.0),
        scored(2, "320193", ["AAPL"], -0.3, 1.5),
        scored(3, "320193", ["AAPL"], 0.9, 1.4),  # below materiality threshold in both
        scored(4, "1045810", ["NVDA"], 0.9, 3.0, specific=0.79),  # below company-specific threshold in both
    ]
    a, b = overnight(), premarket()
    assert a.score == b.score and a.confidence == b.confidence
    assert a.score == pytest.approx((7.5 * 0.6 + 6.5 * -0.3) / TOTAL)
    assert b.payload["methodology_version"] == "spx_issuer_v2"
    assert b.payload["coverage"] == a.payload["coverage"]


def test_unrelated_articles_leave_score_and_confidence_unchanged(warehouse):
    warehouse["articles"] = [scored(1, "320193", ["AAPL"], 0.5, 2.0)]
    base = overnight()
    noise = []
    for i in range(100):
        kind = i % 4
        if kind == 0:
            noise.append(scored(100 + i, f"9{i:05d}", ["AAPL"], -1.0, 3.0))  # nonmember CIK, incidental AAPL
        elif kind == 1:
            noise.append(scored(100 + i, None, [f"X{i}"], -1.0, 3.0))  # nonmember ticker
        elif kind == 2:
            noise.append(scored(100 + i, "320193", ["AAPL"], -1.0, 1.0))  # immaterial
        else:
            noise.append(scored(100 + i, "1045810", ["NVDA"], -1.0, 3.0, specific=0.1))  # macro piece
    warehouse["articles"] = warehouse["articles"] + noise
    after = overnight()
    assert after.score == base.score and after.confidence == base.confidence
    assert after.payload["counts"]["excluded_nonmember_cik"] == 25


def test_cik_leading_zeros_match_and_explicit_nonmember_cik_excludes(warehouse):
    warehouse["articles"] = [scored(1, "0000320193", ["AAPL"], 0.4, 2.0)]
    assert overnight().payload["coverage"]["covered_issuers"] == 1
    warehouse["articles"] = [scored(1, "0001999999", ["AAPL"], 0.4, 2.0)]
    sig = overnight()
    assert sig.score is None and sig.confidence == 0.0


def test_missing_cik_falls_back_to_unambiguous_ticker_only(warehouse):
    warehouse["articles"] = [scored(1, None, ["aapl"], 0.4, 2.0)]
    assert overnight().payload["issuers"][0]["cik"] == "320193"
    warehouse["articles"] = [scored(1, None, ["AAPL", "NVDA"], 0.4, 2.0)]  # two issuers: drop
    sig = overnight()
    assert sig.score is None and sig.payload["counts"]["excluded_ambiguous"] == 1


def test_member_cik_wins_over_conflicting_tickers(warehouse):
    warehouse["articles"] = [scored(1, "1045810", ["AAPL"], 0.4, 2.0)]
    assert [i["cik"] for i in overnight().payload["issuers"]] == ["1045810"]


def test_conflicting_raw_tickers_never_display_and_raw_fields_are_evidence(warehouse):
    # NVIDIA's CIK with a member (AAPL) and a nonmember (ZZZZ) ticker: shown as NVDA everywhere.
    warehouse["articles"] = [scored(1, "0001045810", ["AAPL", "ZZZZ"], 0.6, 2.5)]
    raw = warehouse["articles"][0]
    for sig in (overnight(), premarket()):
        [issuer] = sig.payload["issuers"]
        [story] = issuer["stories"]
        assert (issuer["cik"], issuer["tickers"]) == ("1045810", ["NVDA"])
        assert (story["cik"], story["tickers"]) == ("1045810", ["NVDA"])
        assert (story["article_cik"], story["article_tickers"]) == ("0001045810", ["AAPL", "ZZZZ"])
    [entry] = premarket().payload["tickers"]
    assert (entry["cik"], entry["tickers"], entry["article_tickers"]) == ("1045810", ["NVDA"], ["AAPL", "ZZZZ"])
    assert raw.tickers == ["AAPL", "ZZZZ"] and raw.cik == "0001045810"  # ScoredArticle not mutated
    for text_ in (render.render_premarket(premarket()), render.render_spx_overnight(overnight())):
        assert "NVDA" in text_ and "AAPL" not in text_ and "ZZZZ" not in text_
    assert "<b>NVDA</b>" in render.render_premarket(premarket())


def test_multi_class_issuer_counts_once():
    goog = Company("Alphabet", "1652044", ("GOOGL", "GOOG"), 7.0)
    uni = Universe("2026-11-14", (goog, AAPL), {})
    res = build.score_universe_news(
        [scored(1, None, ["GOOGL", "GOOG"], 0.5, 2.0), scored(2, None, ["GOOG"], 0.1, 2.0)], uni
    )
    assert res.covered_weight == 7.0 and len(res.issuers) == 1
    assert res.pressure == pytest.approx(7.0 * 0.3 / 13.5)


def test_ticker_shared_by_two_universe_issuers_is_ambiguous():
    uni = Universe("x", (Company("A", "1", ("DUP",), 1.0), Company("B", "2", ("DUP",), 1.0)), {})
    res = build.score_universe_news([scored(1, None, ["DUP"], 0.5, 2.0)], uni)
    assert res.pressure is None and res.excluded["ambiguous"] == 1
    res = build.score_universe_news([scored(1, "2", ["DUP"], 0.5, 2.0)], uni)  # CIK resolves it
    assert res.covered_weight == 1.0


def test_repeated_identical_stories_with_different_ids_count_once(warehouse):
    later = NOW
    earlier = NOW - timedelta(hours=1)
    warehouse["articles"] = [
        scored(
            5, "320193", ["AAPL"], 0.9, 3.0, title="Apple beats", url="https://a.com/x?utm_source=t", published=earlier
        ),
        scored(7, "320193", ["AAPL"], 0.2, 2.0, title="Apple beats!", url="https://b.com/y", published=later),
        scored(6, "320193", ["AAPL"], 0.1, 2.0, title="APPLE BEATS", url="https://c.com/z", published=later),
        scored(8, "320193", ["AAPL"], -0.5, 2.0, title="Other", url="https://A.com/x", published=earlier),
    ]
    sig = overnight()
    stories = sig.payload["issuers"][0]["stories"]
    assert [s["id"] for s in stories] == [6]  # latest publication, then lowest id; URL dup chains too
    assert sig.score == pytest.approx(6.5 * 0.1 / TOTAL)
    assert sig.payload["counts"]["duplicates_dropped"] == 3


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 2, 0), (2, 0, 1)])
def test_dedupe_is_a_transitive_url_or_title_component_in_any_order(order):
    # A shares C's URL, B shares C's title: the older bridge C makes A, B and C one story.
    a = scored(3, "320193", ["AAPL"], 0.9, 2.0, title="a", url="https://x.com/s", published=NOW)
    b = scored(1, "320193", ["AAPL"], 0.1, 2.0, title="b", url="https://y.com/s", published=NOW - timedelta(hours=1))
    c = scored(2, "320193", ["AAPL"], -0.5, 2.0, title="b", url="https://x.com/s", published=NOW - timedelta(hours=2))
    items = [(a, b, c)[i] for i in order]
    kept, dropped = build._dedupe(items)
    assert [k.id for k in kept] == [3] and dropped == 2
    # same publication time: the lowest id represents the component
    links = [(9, "a", "x"), (4, "b", "y"), (7, "b", "x")]
    tied = [scored(i, "1", [], 0.0, 2.0, title=t, url=f"https://{u}.com") for i, t, u in links]
    kept, dropped = build._dedupe([tied[i] for i in order])
    assert [k.id for k in kept] == [4] and dropped == 2


def test_same_story_on_two_issuers_counts_for_each():
    res = build.score_universe_news(
        [scored(1, "320193", ["AAPL"], 0.5, 2.0, title="Deal"), scored(2, "1045810", ["NVDA"], 0.5, 2.0, title="Deal")],
        UNIVERSE,
    )
    assert res.covered_weight == TOTAL


def test_lone_tiny_issuer_is_damped():
    tiny = Company("Tiny", "42", ("TINY",), 0.05)
    uni = Universe("x", (NVDA, AAPL, tiny), {})
    res = build.score_universe_news([scored(1, "42", ["TINY"], 1.0, 3.0)], uni)
    assert res.observed_tone == 1.0
    assert res.pressure == pytest.approx(0.05 / 14.05) and res.pressure < 0.01


def test_neutral_zero_counts_as_coverage_and_no_qualifying_news_is_none(warehouse):
    warehouse["articles"] = [scored(1, "320193", ["AAPL"], 0.0, 2.0)]
    sig = overnight()
    assert sig.score == 0.0 and sig.confidence == pytest.approx(round(6.5 / TOTAL, 4))
    warehouse["articles"] = [scored(1, "320193", ["AAPL"], 0.9, 1.0)]
    sig = overnight()
    assert sig.score is None and sig.confidence == 0.0
    assert sig.payload["components"]["observed_news_tone"] is None


def test_no_articles_has_no_read_and_no_breadth_fallback(warehouse):
    warehouse["unscored"] = 12
    for sig in (overnight(), premarket()):
        assert sig.score is None and sig.confidence == 0.0
        assert sig.payload["coverage"]["selected_universe_coverage"] == 0.0
    warehouse["articles"] = [scored(1, None, ["SMOL"], 0.9, 3.0)]  # only non-universe news
    assert overnight().score is None and premarket().score is None


def test_invalid_weights_and_inputs_fail_closed():
    bad = Universe("x", (Company("Bad", "9", ("BAD",), math.nan), AAPL, Company("Neg", "8", ("NEG",), -1.0)), {})
    res = build.score_universe_news([scored(1, "9", ["BAD"], 0.9, 3.0), scored(2, "320193", ["AAPL"], 0.5, 2.0)], bad)
    assert res.total_weight == 6.5 and res.pressure == pytest.approx(0.5)
    assert res.invalid_universe == 2
    res = build.score_universe_news([scored(1, "320193", ["AAPL"], math.inf, 2.0)], UNIVERSE)
    assert res.pressure is None and res.excluded["invalid"] == 1
    res = build.score_universe_news([scored(1, "320193", ["AAPL"], 0.5, math.nan)], UNIVERSE)
    assert res.pressure is None
    empty = Universe("x", (Company("Z", "1", ("Z",), 0.0),), {})
    res = build.score_universe_news([scored(1, "1", ["Z"], 0.5, 2.0)], empty)
    assert res.pressure is None and res.coverage == 0.0


def test_full_index_coverage_only_from_validated_metadata():
    res = build.score_universe_news([scored(1, "320193", ["AAPL"], 0.5, 2.0)], UNIVERSE)
    assert res.full_index_coverage is None
    uni = Universe("x", UNIVERSE.companies, {}, full_index_cap_share=0.6)
    res = build.score_universe_news([scored(1, "320193", ["AAPL"], 0.5, 2.0)], uni)
    assert res.full_index_coverage == pytest.approx(0.6 * 6.5 / TOTAL)
    for bogus in (math.nan, 1.5, 0.0, -0.2):
        uni = Universe("x", UNIVERSE.companies, {}, full_index_cap_share=bogus)
        assert build.score_universe_news([scored(1, "320193", ["AAPL"], 0.5, 2.0)], uni).full_index_coverage is None


def test_load_universe_reads_optional_full_index_share(tmp_path):
    from eventalpha.signals.universe import load_universe

    f = tmp_path / "u.yaml"
    f.write_text('as_of: "x"\ncompanies:\n  - {name: A, cik: "0000320193", tickers: [aapl], weight: 1}\n')
    u = load_universe(f)
    assert u.full_index_cap_share is None and u.companies[0].cik == "320193"
    f.write_text(f.read_text() + "full_index_cap_share: 0.7\n")
    assert load_universe(f).full_index_cap_share == 0.7


# ---------- premarket specifics ----------


def test_premarket_ranks_one_story_per_universe_issuer_and_filters_snippets(warehouse):
    warehouse["articles"] = [
        scored(1, "1045810", ["NVDA"], 0.5, 2.0),
        scored(2, "1045810", ["NVDA"], -0.9, 3.0),  # NVDA's strongest item wins the ranking slot
        scored(3, None, ["AAPL"], 0.6, 1.0),  # below MIN_MATERIALITY: dropped
        scored(4, None, [], 0.9, 3.0),  # no ticker or CIK: dropped
        scored(5, None, ["SMOL"], 0.9, 3.0),  # not in the selected universe
    ]
    warehouse["earnings"] = [{"ticker": "AAPL"}, {"ticker": "SMOL"}]
    warehouse["insider"] = [{"ticker": "NVDA", "value": 1e6}, {"ticker": "SMOL", "value": 2e6}]
    sig = premarket()
    assert [t["title"] for t in sig.payload["tickers"]] == ["Item 2"]
    assert sig.payload["counts"]["material_articles"] == 2 and sig.payload["counts"]["companies"] == 1
    assert sig.score == pytest.approx(7.5 * ((0.5 * 2 - 0.9 * 3) / 5) / TOTAL)
    assert [e["ticker"] for e in sig.payload["earnings_today"]] == ["AAPL"]
    assert [b["ticker"] for b in sig.payload["insider_buys"]] == ["NVDA"]
    assert all(call is not None for call in warehouse["earnings_calls"])


# ---------- rendering ----------


def test_render_v2_says_news_pressure_and_selected_universe_coverage(warehouse):
    warehouse["articles"] = [scored(1, "320193", ["AAPL"], 0.5, 2.0)]
    text = render.render_spx_overnight(overnight())
    assert "SPX overnight news pressure" in text and "Coverage of selected universe" in text
    assert "full-index coverage unknown" in text and "confidence" not in text.lower()
    text = render.render_premarket(premarket())
    assert "SPX premarket news pressure" in text and "Coverage of selected universe" in text


def test_render_legacy_payload_unchanged():
    payload = {
        "market_close": [],
        "counts": {"company_specific": 3, "megacap_articles": 1, "unscored": 0},
        "universe_size": 100,
        "megacap_news": [],
        "earnings_today": [],
        "earnings_next_session": [],
        "macro_next_session": [],
    }
    sig = build.Signal("spx_overnight", date(2026, 11, 13), NOW, 0.3, 0.42, payload, {})
    text = render.render_spx_overnight(sig)
    assert "🟢 bullish +0.30 · confidence 42%" in text and "3 company items (1 top-100)" in text
    legacy_pm = {
        "counts": {"companies": 2, "unscored": 0},
        "premarket_moves": [],
        "cpi_surprise": [],
        "macro_today": [],
        "tickers": [],
        "insider_buys": [],
        "earnings_today": [],
    }
    text = render.render_premarket(build.Signal("premarket", date(2026, 11, 13), NOW, -0.2, 0.1, legacy_pm, {}))
    assert "news tone 🔴 bearish -0.20 · 2 companies with material news" in text
