"""Builds the two signals from warehouse data. Rules are deliberately simple and transparent:
every number in an alert traces back to rows a reader can query.

Both signals share one issuer-level methodology (`spx_issuer_v2`, see `score_universe_news`):
company-specific, material news about the selected S&P 500 universe (config/spx_universe.yaml),
one contribution per issuer, weighted by its cap weight over the *whole* selected universe.
The score is a news-pressure summary, not a forecast or a probability.

Both are research signals, not trading advice.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import Engine

from eventalpha.signals import inputs
from eventalpha.signals.universe import Company, Universe, normalize_cik, normalize_ticker

METHODOLOGY_VERSION = "spx_issuer_v2"
MIN_COMPANY_SPECIFIC = 0.8
MIN_MATERIALITY = 1.5  # 0 routine .. 3 major
TOP_TICKERS = 15
TOP_ISSUERS = 10
_TRACKING_PARAMS = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid|cmpid|ref|src)$", re.I)


@dataclass
class Signal:
    signal_type: str
    session_date: date
    generated_at: datetime
    score: float | None
    confidence: float | None
    payload: dict[str, Any] = field(default_factory=dict)
    inputs_as_of: dict[str, Any] = field(default_factory=dict)

    def row(self) -> dict[str, Any]:
        return {
            "signal_type": self.signal_type,
            "session_date": self.session_date,
            "generated_at": self.generated_at,
            "score": self.score,
            "confidence": self.confidence,
            "payload": self.payload,
            "inputs_as_of": self.inputs_as_of,
        }


def _json(obj: Any) -> Any:
    """Recursively make a payload JSON-safe (Decimal → float, dates → ISO strings)."""
    if isinstance(obj, dict):
        return {k: _json(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [_json(v) for v in obj]
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, date | datetime):
        return obj.isoformat()
    return obj


def _clip(x: float) -> float:
    return max(-1.0, min(1.0, x))


def _weighted(items: list[tuple[float, float]]) -> float | None:
    """Weighted mean of (value, weight) pairs, None if there's no weight."""
    total = sum(w for _, w in items)
    return sum(v * w for v, w in items) / total if total else None


def _round(x: float | None, n: int = 4) -> float | None:
    return None if x is None else round(x, n)


def _finite(*xs: Any) -> bool:
    try:
        return all(math.isfinite(float(x)) for x in xs)
    except (TypeError, ValueError):
        return False


def _article_brief(a: inputs.ScoredArticle, issuer: Company) -> dict[str, Any]:
    """A story attributed to its resolved issuer: `cik`/`tickers` are the issuer's (what was
    scored), never the article's raw fields, which can conflict (a member CIK beats stray tickers).
    The raw values are kept as evidence in `article_cik`/`article_tickers`."""
    return {
        "id": a.id,
        "cik": normalize_cik(issuer.cik),
        "tickers": list(issuer.tickers),
        "article_cik": a.cik,
        "article_tickers": list(a.tickers or []),
        "title": a.title,
        "url": a.url,
        "form_type": a.form_type,
        "sentiment": a.sentiment,
        "sentiment_score": round(a.sentiment_score, 3),
        "materiality": round(a.materiality, 2),
        "events": a.top_events(),
        "published_at": a.published_at.isoformat(),
    }


# ---------- shared issuer-level engine (spx_issuer_v2) ----------


def canonical_url(url: str | None) -> str | None:
    """Scheme-less, lower-case host without www., no fragment, tracking params or trailing slash."""
    if not url:
        return None
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    if not host:
        return None
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not _TRACKING_PARAMS.match(k)))
    return urlunsplit(("", host, parts.path.rstrip("/"), query, ""))


def normalized_title(title: str | None) -> str | None:
    t = " ".join(re.sub(r"[^0-9a-z]+", " ", (title or "").lower()).split())
    return t or None


@dataclass
class IssuerNews:
    company: Company
    weight: float
    stories: list[inputs.ScoredArticle]  # deduplicated, latest first
    tone: float  # materiality-weighted mean sentiment of its stories

    @property
    def contribution(self) -> float:  # weight × tone, before dividing by the selected universe's weight
        return self.weight * self.tone


@dataclass
class UniverseNewsScore:
    pressure: float | None  # Σ wᵢ·toneᵢ over covered issuers / Σ w over ALL selected issuers
    observed_tone: float | None  # the same, divided by covered weight only (covered issuers' tone)
    coverage: float  # covered weight / total selected weight (0 when nothing qualifies)
    covered_weight: float
    total_weight: float
    selected_issuers: int
    full_index_coverage: float | None
    issuers: list[IssuerNews]
    qualifying: int  # articles passing thresholds and matched to an issuer, before dedup
    duplicates: int
    excluded: dict[str, int]
    invalid_universe: int  # selected companies dropped for a missing/non-finite/non-positive weight


def _resolve(
    a: inputs.ScoredArticle, by_cik: dict[str, Company], ticker_owner: dict[str, Company | None]
) -> tuple[Company | None, str | None]:
    """The selected issuer an article is about, or (None, reason). A known CIK decides: a member
    CIK wins over conflicting tickers, a nonmember CIK excludes even if a member ticker is
    mentioned. Without a CIK, the tickers must name exactly one issuer (share classes count once)."""
    cik = normalize_cik(a.cik)
    if cik is not None:
        company = by_cik.get(cik)
        return (company, None) if company else (None, "nonmember_cik")
    tickers = {normalize_ticker(t) for t in (a.tickers or []) if str(t).strip()}
    if not tickers:
        return None, "unmatched"
    owners: set[str] = set()
    matched: Company | None = None
    for t in tickers:
        if t not in ticker_owner:
            owners.add("?" + t)  # a nonmember issuer is mentioned too
            continue
        owner = ticker_owner[t]
        if owner is None:  # the ticker belongs to more than one selected issuer
            return None, "ambiguous"
        owners.add(owner.cik)
        matched = owner
    if matched is None:
        return None, "unmatched"
    if len(owners) > 1:
        return None, "ambiguous"
    return matched, None


def _dedupe(articles: list[inputs.ScoredArticle]) -> tuple[list[inputs.ScoredArticle], int]:
    """One article per story: articles sharing a canonical URL OR a normalized title are linked,
    and each connected component (transitive closure) is one story. Each story keeps its latest
    publication, then lowest id, so the result doesn't depend on input order."""
    ordered = sorted(articles, key=lambda a: (-a.published_at.timestamp(), a.id))
    parent = list(range(len(ordered)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first_with_key: dict[tuple[str, str], int] = {}
    for i, a in enumerate(ordered):
        for kind, value in (("u", canonical_url(a.url)), ("t", normalized_title(a.title))):
            if value is None:
                continue
            j = first_with_key.setdefault((kind, value), i)
            ri, rj = find(i), find(j)
            if ri != rj:
                parent[max(ri, rj)] = min(ri, rj)  # the root stays the best-ranked member
    kept = [a for i, a in enumerate(ordered) if find(i) == i]
    return kept, len(articles) - len(kept)


def score_universe_news(articles: list[inputs.ScoredArticle], universe: Universe) -> UniverseNewsScore:
    """News pressure on the selected universe, the one scoring rule for premarket and overnight."""
    valid = [c for c in universe.companies if _finite(c.weight) and c.weight > 0 and normalize_cik(c.cik) is not None]
    invalid_universe = len(universe.companies) - len(valid)
    total = sum(c.weight for c in valid)
    by_cik = {cik: c for c in valid if (cik := normalize_cik(c.cik)) is not None}
    ticker_owner: dict[str, Company | None] = {}
    for c in valid:
        for t in {normalize_ticker(t) for t in c.tickers}:
            ticker_owner[t] = c if t not in ticker_owner or ticker_owner[t] is c else None

    excluded = {"invalid": 0, "below_threshold": 0, "nonmember_cik": 0, "ambiguous": 0, "unmatched": 0}
    grouped: dict[str, tuple[Company, list[inputs.ScoredArticle]]] = {}
    for a in articles:
        if not _finite(a.sentiment_score, a.materiality, a.company_specific) or not (
            -1 <= a.sentiment_score <= 1 and 0 <= a.materiality <= 3 and 0 <= a.company_specific <= 1
        ):
            excluded["invalid"] += 1
            continue
        if a.materiality < MIN_MATERIALITY or a.company_specific < MIN_COMPANY_SPECIFIC:
            excluded["below_threshold"] += 1
            continue
        company, reason = _resolve(a, by_cik, ticker_owner)
        if company is None:
            excluded[reason or "unmatched"] += 1
            continue
        grouped.setdefault(company.cik, (company, []))[1].append(a)

    issuers, duplicates = [], 0
    for company, items in grouped.values():
        stories, dropped = _dedupe(items)
        duplicates += dropped
        tone = _weighted([(a.sentiment_score, a.materiality) for a in stories])
        if tone is not None:
            issuers.append(IssuerNews(company, company.weight, stories, tone))
    issuers.sort(key=lambda i: (-abs(i.contribution), -i.weight, i.company.cik))

    covered = sum(i.weight for i in issuers)
    if not issuers or total <= 0:
        pressure = tone = None
        coverage = 0.0
    else:
        weighted_sum = sum(i.contribution for i in issuers)
        pressure, tone, coverage = _clip(weighted_sum / total), _clip(weighted_sum / covered), covered / total
    share = universe.full_index_cap_share
    full = coverage * share if share is not None and _finite(share) and 0 < share <= 1 else None
    return UniverseNewsScore(
        pressure=pressure,
        observed_tone=tone,
        coverage=coverage,
        covered_weight=covered,
        total_weight=total,
        selected_issuers=len(valid),
        full_index_coverage=full,
        issuers=issuers,
        qualifying=sum(len(items) for _, items in grouped.values()),
        duplicates=duplicates,
        excluded=excluded,
        invalid_universe=invalid_universe,
    )


def _v2_payload(res: UniverseNewsScore, universe: Universe, window_start: datetime, now: datetime, unscored: int):
    """Fields both signals share: version, components, coverage, counts and issuer evidence."""
    return {
        "methodology_version": METHODOLOGY_VERSION,
        "window": {"start": window_start.isoformat(), "end": now.isoformat()},
        "components": {
            "news_pressure": _round(res.pressure),
            "observed_news_tone": _round(res.observed_tone),
            "selected_universe_coverage": round(res.coverage, 4),
        },
        "coverage": {
            "covered_issuers": len(res.issuers),
            "selected_issuers": res.selected_issuers,
            "covered_weight": round(res.covered_weight, 4),
            "total_selected_weight": round(res.total_weight, 4),
            "selected_universe_coverage": round(res.coverage, 4),
            # Only with a validated universe `full_index_cap_share`; otherwise unknown, never assumed.
            "full_index_coverage": _round(res.full_index_coverage),
            "full_index_cap_share": universe.full_index_cap_share,
            "weight_basis": universe.weight_basis,
            "invalid_universe_entries": res.invalid_universe,
        },
        "thresholds": {"min_materiality": MIN_MATERIALITY, "min_company_specific": MIN_COMPANY_SPECIFIC},
        "counts": {
            "articles_scored_in_window": None,  # filled by the caller
            "qualifying_articles": res.qualifying,
            "stories": sum(len(i.stories) for i in res.issuers),
            "duplicates_dropped": res.duplicates,
            "excluded_invalid": res.excluded["invalid"],
            "excluded_below_threshold": res.excluded["below_threshold"],
            "excluded_nonmember_cik": res.excluded["nonmember_cik"],
            "excluded_ambiguous": res.excluded["ambiguous"],
            "excluded_unmatched": res.excluded["unmatched"],
            "unscored": unscored,
        },
        "issuers": [
            {
                "company": i.company.name,
                "cik": normalize_cik(i.company.cik),
                "tickers": list(i.company.tickers),
                "cap_weight": i.weight,
                "tone": round(i.tone, 4),
                "pressure_contribution": round(i.contribution / res.total_weight, 4),
                "stories": [_article_brief(a, i.company) for a in i.stories],
            }
            for i in res.issuers[:TOP_ISSUERS]
        ],
        "universe_as_of": universe.as_of,
        "universe_size": len(universe.companies),
    }


def _market_moves(snap: dict[str, dict[str, Any]], context: dict[str, str]) -> list[dict[str, Any]]:
    moves = []
    for sym, label in context.items():
        q = snap.get(sym)
        if not q or q.get("last") is None:
            continue
        chg = q.get("change_pct")
        prev = q.get("prev_close")
        if prev is None or float(prev) == float(q["last"]):  # index quotes after hours: use daily bars
            prev = q.get("bar_prev_close")
            chg = (float(q["last"]) / float(prev) - 1) * 100 if prev else chg
        moves.append(
            {
                "symbol": sym,
                "label": label,
                "last": float(q["last"]),
                "change_pct": round(float(chg), 2) if chg is not None else None,
            }
        )
    return moves


def _econ_brief(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "title": e["title"],
            "importance": e["importance"],
            "time": e["scheduled_at"].strftime("%H:%M") if e["scheduled_at"] else None,
        }
        for e in events
    ]


def _score_and_confidence(res: UniverseNewsScore) -> tuple[float | None, float]:
    """`confidence` keeps its column for compatibility but stores covered / total selected cap
    weight: a data-coverage share, not a probability."""
    return res.pressure, round(res.coverage, 4)


# ---------- 16:45 SPX overnight ----------


def build_spx_overnight(
    engine: Engine,
    universe: Universe,
    session_date: date,
    window_start: datetime,
    now: datetime,
    next_session: date | None,
) -> Signal:
    articles = inputs.scored_articles(engine, window_start, now)
    res = score_universe_news(articles, universe)
    score, confidence = _score_and_confidence(res)
    unscored = inputs.unscored_count(engine, window_start, now)

    universe_tickers = universe.tickers()
    tomorrow_events = inputs.econ_events_on(engine, next_session) if next_session else []
    payload = _v2_payload(res, universe, window_start, now, unscored)
    payload["counts"]["articles_scored_in_window"] = len(articles)
    payload |= {
        "earnings_today": inputs.earnings_on(engine, session_date, universe_tickers),
        "earnings_next_session": inputs.earnings_on(engine, next_session, universe_tickers) if next_session else [],
        "macro_next_session": _econ_brief(tomorrow_events),
        "macro_risk_next_session": any(e["importance"] == "high" for e in tomorrow_events),
        "inflation_nowcast": inputs.latest_nowcast(engine),
        "market_close": _market_moves(inputs.snapshot(engine, session_date, "close"), universe.context_symbols),
    }
    return Signal("spx_overnight", session_date, now, score, confidence, _json(payload), inputs.freshness(engine))


# ---------- 09:15 premarket ----------


def build_premarket(
    engine: Engine, universe: Universe, session_date: date, window_start: datetime, now: datetime
) -> Signal:
    articles = inputs.scored_articles(engine, window_start, now)
    res = score_universe_news(articles, universe)
    score, confidence = _score_and_confidence(res)
    unscored = inputs.unscored_count(engine, window_start, now)

    # One entry per covered issuer: its strongest story (materiality × strength of sentiment).
    def strength(a: inputs.ScoredArticle) -> float:
        return a.materiality * abs(a.sentiment_score)

    best = [(max(i.stories, key=lambda a: (strength(a), -a.id)), i.company) for i in res.issuers]
    ranked = sorted(best, key=lambda ac: (-strength(ac[0]), ac[0].id))[:TOP_TICKERS]

    universe_tickers = universe.tickers()
    members = set(universe_tickers)
    payload = _v2_payload(res, universe, window_start, now, unscored)
    payload["counts"] |= {
        "articles_scored_in_window": len(articles),
        "material_articles": payload["counts"]["stories"],  # legacy names, now universe-only stories
        "companies": len(res.issuers),
    }
    payload |= {
        "tickers": [_article_brief(a, company) for a, company in ranked],
        "insider_buys": [
            b
            for b in inputs.insider_buys(engine, window_start - timedelta(hours=8))
            if normalize_ticker(b.get("ticker") or "") in members
        ][:10],
        "earnings_today": inputs.earnings_on(engine, session_date, universe_tickers),
        "macro_today": _econ_brief(inputs.econ_events_on(engine, session_date)),
        "cpi_surprise": inputs.cpi_surprises(engine, session_date)
        if any("Consumer Price Index" in e["title"] for e in inputs.econ_events_on(engine, session_date))
        else [],
        "premarket_moves": _market_moves(inputs.snapshot(engine, session_date, "premarket"), universe.context_symbols),
    }
    return Signal("premarket", session_date, now, score, confidence, _json(payload), inputs.freshness(engine))
