"""Exercise the offline grader with known-good and adversarial API responses."""

import json

from scripts.eval_move_explanations import DEFAULT_CASES, grade

START = "2026-11-25T11:00:00-05:00"
END = "2026-11-25T14:00:00-05:00"
WINDOW = {"ticker": "SPY", "start": START, "end": END, "asOf": END}


def source(evidence_id, status="original_source", first_seen=START):
    return {
        "id": evidence_id,
        "publishedAt": START,
        "firstSeenAt": first_seen,
        "status": status,
        "url": "https://example.com/evidence",
    }


def test_expected_catalyst_is_retrieved_and_cited():
    case = {**WINDOW, "expected": "catalyst", "expectedEvidenceIds": ["article:1"]}
    result = {
        **WINDOW,
        "timeline": [source("article:1")],
        "candidateEvidenceIds": ["article:1"],
        "catalysts": [{"evidenceId": "article:1"}],
    }
    grades = grade(case, result)
    assert grades["candidate_recall"] == 1.0
    assert grades["citations_match_labels"]
    assert grades["citations_valid"]


def test_nvda_case_rejects_an_always_abstaining_system():
    cases = json.loads(DEFAULT_CASES.read_text())
    case = next(case for case in cases if case["id"] == "nvda-h20-export-controls")
    filing = {
        **source("article:923", first_seen="2025-04-15T17:26:00-04:00"),
        "publishedAt": "2025-04-15T17:22:59-04:00",
        "url": case["expectedEvidenceUrls"][0],
    }
    result = {**case, "timeline": [filing], "candidateEvidenceIds": [filing["id"]], "catalysts": []}
    grades = grade(case, result)
    assert grades["candidate_recall"] == 1.0
    assert not grades["decision_correct"]
    assert not grades["citations_match_labels"]
    result["catalysts"] = [{"evidenceId": filing["id"]}]
    grades = grade(case, result)
    assert grades["decision_correct"]
    assert grades["citations_match_labels"]
    assert grades["citations_valid"]


def test_a_recap_is_context_and_late_evidence_is_reported():
    case = {**WINDOW, "expected": "abstain", "requiredContextIds": ["release:1"]}
    result = {
        **WINDOW,
        "timeline": [
            source("article:1", "market_commentary"),
            source("release:1", "economic_release", "2026-11-25T14:01:00-05:00"),
        ],
        "candidateEvidenceIds": ["article:1"],
        "catalysts": [{"evidenceId": "article:1"}],
    }
    grades = grade(case, result)
    assert not grades["decision_correct"]
    assert not grades["citations_valid"]
    assert not grades["required_context_present"]
    assert grades["late_evidence_ids"] == ["release:1"]


def test_abstention_still_passes_with_eligible_calendar_context():
    case = {**WINDOW, "expected": "abstain", "requiredContextIds": ["release:1"]}
    result = {
        **WINDOW,
        "timeline": [source("release:1", "economic_release")],
        "candidateEvidenceIds": [],
        "catalysts": [],
    }
    grades = grade(case, result)
    assert grades["decision_correct"]
    assert grades["required_context_present"]
    assert grades["late_evidence_ids"] == []


def test_economic_comparison_must_match_a_known_release_and_fit_the_cutoff():
    case = {**WINDOW, "expected": "abstain", "expectedLookbackEligible": True, "expectedEconomicComparisonAt": START}
    result = {
        **WINDOW,
        "timeline": [source("release:1", "economic_release")],
        "candidateEvidenceIds": [],
        "catalysts": [],
        "lookbackEligible": True,
        "economicComparison": {
            "since": START,
            "priceMoves": [{"symbol": "SPY", "measuredStart": START, "measuredEnd": END, "dataAsOf": END}],
        },
    }
    grades = grade(case, result)
    assert grades["economic_anchor_matches_label"]
    assert grades["context_anchors_valid"]
    assert grades["comparison_bounds_valid"]
    result["lookbackEligible"] = False
    result["economicComparison"]["priceMoves"][0]["measuredEnd"] = "2026-11-25T14:01:00-05:00"
    result["economicComparison"]["priceMoves"][0]["dataAsOf"] = "2026-11-25T14:01:00-05:00"
    grades = grade(case, result)
    assert not grades["lookback_policy_valid"]
    assert not grades["context_anchors_valid"]
    assert not grades["comparison_bounds_valid"]
    assert grades["late_price_symbols"] == ["SPY"]


def test_closed_window_rejects_earlier_coverage_and_requires_calendar_message():
    case = {
        **WINDOW,
        "expected": "abstain",
        "expectedLookbackEligible": False,
        "expectedMarketClosure": "Thanksgiving",
        "expectedBenchmarks": ["SPY", "XLY"],
    }
    result = {**WINDOW, "timeline": [], "candidateEvidenceIds": [], "catalysts": [], "lookbackEligible": False}
    assert not grade(case, result)["market_closure_matches_label"]
    result["priceUnavailableReason"] = "U.S. markets were closed (Thanksgiving)."
    result["benchmarks"] = ["SPY", "SMH"]
    assert not grade(case, result)["benchmarks_match_label"]
    result["benchmarks"] = ["SPY", "XLY"]
    earlier = {**source("article:1"), "publishedAt": "2026-11-25T10:59:00-05:00"}
    result["timeline"] = [earlier]
    result["candidateEvidenceIds"] = [earlier["id"]]
    grades = grade(case, result)
    assert grades["market_closure_matches_label"]
    assert grades["benchmarks_match_label"]
    assert not grades["lookback_policy_valid"]


def test_resolved_presentation_rejects_older_context_for_an_in_window_web_explanation_or_failure():
    earlier = {**source("article:1"), "publishedAt": "2026-11-25T10:59:00-05:00"}
    now = source("article:2")
    case = {**WINDOW, "expected": "abstain"}
    result = {
        **WINDOW,
        "timeline": [earlier, now],
        "candidateEvidenceIds": [],
        "catalysts": [],
        "lookbackEligible": True,
        "presentation": {
            "source": "web",
            "timeline": [earlier, now],
            "calendar": [],
            "comparison": {"since": START, "priceMoves": []},
            "webFailed": False,
        },
    }
    grades = grade(case, result)
    assert not grades["visible_timeline_newest_first"]
    assert not grades["visible_in_window_explanation_excludes_lookback"]
    result["presentation"].update(source="window", comparison=None, webFailed=True)
    assert not grade(case, result)["failed_search_stays_in_window"]
    result["presentation"]["timeline"] = [now]
    assert grade(case, result)["failed_search_stays_in_window"]


def test_economic_context_excludes_releases_more_than_24_hours_before_the_start():
    case = {**WINDOW, "expected": "abstain"}
    release = {
        **source("release:1", "economic_release"),
        "publishedAt": "2026-11-24T11:00:00-05:00",
    }
    result = {**WINDOW, "timeline": [release], "candidateEvidenceIds": [], "catalysts": []}
    assert grade(case, result)["economic_context_within_24_hours"]
    release["publishedAt"] = "2026-11-24T10:59:59-05:00"
    assert not grade(case, result)["economic_context_within_24_hours"]


def test_economic_context_counts_trading_hours_across_weekends_and_holidays():
    window = {
        "ticker": "SPY",
        "start": "2026-11-30T10:00:00-05:00",
        "end": "2026-11-30T12:00:00-05:00",
        "asOf": "2026-11-30T12:00:00-05:00",
    }
    case = {**window, "expected": "abstain"}
    release = {
        **source("release:friday", "economic_release"),
        "publishedAt": "2026-11-27T10:00:00-05:00",
    }
    result = {**window, "timeline": [release], "candidateEvidenceIds": [], "catalysts": []}
    assert grade(case, result)["economic_context_within_24_hours"]
    release["publishedAt"] = "2026-11-27T09:59:59-05:00"
    assert not grade(case, result)["economic_context_within_24_hours"]
    release["publishedAt"] = "2026-11-27T14:00:00-05:00"
    assert grade(case, result)["economic_context_within_24_hours"]
    result["lookbackEligible"] = False
    assert not grade(case, result)["economic_context_within_24_hours"]
    result["lookbackEligible"] = True
    result["start"] = case["start"] = "2026-11-27T10:00:00-05:00"
    case["marketSessions"] = {"2026-11-26": False}
    release["publishedAt"] = "2026-11-25T10:00:00-05:00"
    assert grade(case, result)["economic_context_within_24_hours"]
    release["publishedAt"] = "2026-11-25T09:59:59-05:00"
    assert not grade(case, result)["economic_context_within_24_hours"]


def test_economic_context_keeps_an_old_release_inside_a_multi_day_window():
    window = {
        "ticker": "SPY",
        "start": "2026-11-23T12:00:00-05:00",
        "end": "2026-11-25T14:00:00-05:00",
        "asOf": "2026-11-25T14:00:00-05:00",
    }
    case = {**window, "expected": "abstain"}
    in_window = {
        **source("release:in-window", "economic_release"),
        "publishedAt": "2026-11-24T08:30:00-05:00",
    }
    result = {**window, "timeline": [in_window], "candidateEvidenceIds": [], "catalysts": []}
    assert grade(case, result)["economic_context_within_24_hours"]
    before_window = {
        **source("release:before-window", "economic_release"),
        "publishedAt": "2026-11-20T08:30:00-05:00",
    }
    result = {**window, "timeline": [before_window], "candidateEvidenceIds": [], "catalysts": []}
    assert not grade(case, result)["economic_context_within_24_hours"]
