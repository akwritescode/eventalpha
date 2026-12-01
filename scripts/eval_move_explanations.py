#!/usr/bin/env python3
"""Capture and score EventAlpha move explanations against point-in-time labels."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

DEFAULT_CASES = Path(__file__).resolve().parents[1] / "evals" / "move_explanations.json"
WINDOW_FIELDS = ("start", "end", "asOf")
RELEASE_LOOKBACK = timedelta(hours=24)
NEW_YORK = ZoneInfo("America/New_York")


def instant(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError(f"Timestamp requires a timezone: {value}")
    return result


def economic_release_floor(start: datetime, market_sessions: dict[str, bool]) -> datetime:
    """Count whole trading dates, using the API's weekday default for missing sessions."""
    day = start.astimezone(NEW_YORK).date()
    segment_end = start.astimezone(UTC)
    remaining = RELEASE_LOOKBACK
    for _ in range(21):
        day_start = datetime.combine(day, time.min, NEW_YORK).astimezone(UTC)
        if market_sessions.get(day.isoformat(), day.weekday() < 5):
            span = segment_end - day_start
            if span >= remaining:
                return segment_end - remaining
            remaining -= span
        segment_end = day_start
        day -= timedelta(days=1)
    return segment_end


def fetch(base_url: str, case: dict) -> dict:
    ticker = quote(case["ticker"], safe="")
    query = urlencode({**{field: case[field] for field in WINDOW_FIELDS}, "resolve": "true"})
    url = f"{base_url.rstrip('/')}/api/v1/tickers/{ticker}/move-explanation?{query}"
    with urlopen(url, timeout=90) as response:
        data = json.load(response)["data"]
    if not data.get("presentation"):
        raise ValueError(f"{case['id']}: API did not return a resolved presentation")
    return data


def grade(case: dict, result: dict) -> dict:
    cutoff = instant(case["asOf"])
    start = instant(case["start"])
    end = instant(case["end"])
    evidence = {item["id"]: item for item in result["timeline"]}
    candidates = result["candidateEvidenceIds"]
    cited = [item["evidenceId"] for item in result["catalysts"]]
    expected = set(case.get("expectedEvidenceIds", []))
    expected_citations = set(case.get("acceptedCitationIds", expected))
    expected_urls = set(case.get("expectedEvidenceUrls", []))
    citation_urls = set(case.get("acceptedCitationUrls", expected_urls))
    retrieved_urls = {evidence[item].get("url") for item in candidates if item in evidence}
    labeled_citations = expected_citations | {item for item, row in evidence.items() if row.get("url") in citation_urls}
    required_context = set(case.get("requiredContextIds", []))
    eligible_status = {"original_source", "explains_move"}
    late_evidence = {
        item["id"]
        for item in evidence.values()
        if any(
            item.get(field) and instant(item[field]) > cutoff for field in ("publishedAt", "firstSeenAt", "verifiedAt")
        )
    }
    eligible_ids = {
        item["id"]
        for item in evidence.values()
        if item["id"] not in late_evidence and instant(item["publishedAt"]) <= end
    }
    eligible_citations = {
        evidence_id
        for evidence_id in eligible_ids
        if evidence[evidence_id]["status"] in eligible_status and evidence[evidence_id].get("url")
    }
    abstains = case["expected"] == "abstain"
    catalyst_comparison = result.get("catalystComparison")
    economic_comparison = result.get("economicComparison")
    comparisons = [comparison for comparison in (catalyst_comparison, economic_comparison) if comparison]
    late_prices = sorted(
        {
            price["symbol"]
            for price in result.get("priceMoves", []) + [price for c in comparisons for price in c["priceMoves"]]
            if price.get("dataAsOf") and instant(price["dataAsOf"]) > cutoff
        }
    )
    lookback_eligible = result.get("lookbackEligible")
    context_anchors_valid = (
        not catalyst_comparison
        or bool(
            cited
            and cited[0] in evidence
            and instant(catalyst_comparison["since"]) == instant(evidence[cited[0]]["publishedAt"])
        )
    ) and (
        not economic_comparison
        or (
            not cited
            and lookback_eligible is True
            and any(
                evidence_id in eligible_ids
                and item["status"] == "economic_release"
                and instant(item["publishedAt"]) == instant(economic_comparison["since"])
                for evidence_id, item in evidence.items()
            )
        )
    )
    comparison_bounds_valid = all(
        instant(price["measuredStart"]) <= instant(comparison["since"]) < instant(price["measuredEnd"]) <= end
        for comparison in comparisons
        for price in comparison["priceMoves"]
    )
    expected_economic_anchor = case.get("expectedEconomicComparisonAt")
    presentation = result.get("presentation")
    visible_times = [instant(item["publishedAt"]) for item in presentation["timeline"]] if presentation else []
    visible_earlier = any(at < start for at in visible_times)
    selected_source = presentation["source"] if presentation else None
    visible_calendar = presentation["calendar"] if presentation else []
    macro_floor = start if lookback_eligible is False else economic_release_floor(start, case.get("marketSessions", {}))
    visible_comparison = presentation["comparison"] if presentation else None
    resolved_anchor = instant(visible_comparison["since"]) if visible_comparison else None
    return {
        "window_matches": result["ticker"] == case["ticker"]
        and all(instant(result[field]) == instant(case[field]) for field in WINDOW_FIELDS),
        "candidate_recall": (
            (len(expected.intersection(candidates)) + len(expected_urls.intersection(retrieved_urls)))
            / (len(expected) + len(expected_urls))
            if expected or expected_urls
            else None
        ),
        "shortlist_valid": len(set(candidates)) == len(candidates) and set(candidates) <= eligible_ids,
        "decision_correct": not cited if abstains else bool(cited),
        "citations_valid": set(cited) <= eligible_citations,
        "citations_match_labels": (not cited if abstains else bool(cited) and set(cited) <= labeled_citations),
        "required_context_present": required_context <= eligible_ids,
        "lookback_policy_valid": lookback_eligible is not False
        or (
            economic_comparison is None
            and all(
                instant(evidence[item]["publishedAt"]) >= start for item in set(candidates + cited) & evidence.keys()
            )
        ),
        "lookback_matches_label": "expectedLookbackEligible" not in case
        or lookback_eligible is case["expectedLookbackEligible"],
        "market_closure_matches_label": "expectedMarketClosure" not in case
        or case["expectedMarketClosure"].casefold() in (result.get("priceUnavailableReason") or "").casefold(),
        "benchmarks_match_label": "expectedBenchmarks" not in case
        or set(result.get("benchmarks", [])) == set(case["expectedBenchmarks"]),
        "context_anchors_valid": context_anchors_valid,
        "visible_timeline_newest_first": visible_times == sorted(visible_times, reverse=True),
        "visible_lookback_eligible": not visible_earlier or lookback_eligible is True,
        "visible_in_window_explanation_excludes_lookback": not visible_earlier
        or selected_source not in {"official", "web"}
        or (resolved_anchor is not None and resolved_anchor < start),
        "visible_calendar_matches_anchor": (selected_source == "calendar") == bool(visible_calendar)
        and all(
            item["id"] in eligible_ids and instant(item["publishedAt"]) == resolved_anchor for item in visible_calendar
        ),
        "economic_context_within_24_hours": all(
            macro_floor <= published <= end
            for published in (
                instant(item["publishedAt"])
                for item in [*evidence.values(), *visible_calendar]
                if item["status"] == "economic_release"
            )
        ),
        "failed_search_stays_in_window": not presentation
        or not presentation["webFailed"]
        or (selected_source == "window" and not visible_earlier and not visible_calendar),
        "comparison_bounds_valid": comparison_bounds_valid,
        "economic_anchor_matches_label": expected_economic_anchor is None
        or (
            economic_comparison is not None
            and instant(economic_comparison["since"]) == instant(expected_economic_anchor)
        ),
        "late_evidence_ids": sorted(late_evidence),
        "late_price_symbols": late_prices,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--base-url", help="EventAlpha API origin")
    source.add_argument("--responses", type=Path, help="Previously saved responses keyed by case ID")
    parser.add_argument("--save-responses", type=Path, help="Save the responses used in this run")
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text())
    if not cases or len({case["id"] for case in cases}) != len(cases):
        parser.error("The eval set must contain unique case IDs and at least one case.")
    for case in cases:
        expected = case["expected"]
        if expected not in {"abstain", "catalyst"}:
            parser.error(f"Unknown expected decision for {case['id']}: {expected}")
        if expected == "catalyst" and not any(
            case.get(field)
            for field in ("acceptedCitationIds", "expectedEvidenceIds", "acceptedCitationUrls", "expectedEvidenceUrls")
        ):
            parser.error(f"Catalyst case {case['id']} needs at least one accepted citation ID or URL.")
    responses = (
        json.loads(args.responses.read_text())
        if args.responses
        else {case["id"]: fetch(args.base_url, case) for case in cases}
    )
    if args.save_responses:
        args.save_responses.write_text(json.dumps(responses, indent=2) + "\n")
    report = {case["id"]: grade(case, responses[case["id"]]) for case in cases}
    failed = [
        case_id
        for case_id, metrics in report.items()
        if any(value is False for value in metrics.values())
        or metrics["late_evidence_ids"]
        or metrics["late_price_symbols"]
        or metrics["candidate_recall"] not in (None, 1.0)
    ]
    print(json.dumps({"cases": report, "passed": len(report) - len(failed), "failed": failed}, indent=2))
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
