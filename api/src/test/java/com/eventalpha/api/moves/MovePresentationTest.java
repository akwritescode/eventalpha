package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;

import com.eventalpha.api.moves.MoveRepository.Catalyst;
import com.eventalpha.api.moves.MoveRepository.Evidence;
import com.eventalpha.api.moves.MoveRepository.Explanation;
import com.eventalpha.api.moves.MoveRepository.ReturnComparison;
import java.time.Instant;
import java.util.List;
import org.junit.jupiter.api.Test;

class MovePresentationTest {

    private static final Instant START = Instant.parse("2026-11-25T17:00:00Z");
    private static final Instant END = START.plusSeconds(3600);
    private static final Instant RELEASE = START.minusSeconds(1800);
    private static final Evidence EARLIER = evidence("earlier", RELEASE.minusSeconds(60), "before", "original_source");
    private static final Evidence EARLY = evidence("early", START, "during", "original_source");
    private static final Evidence LATE = evidence("late", END.minusSeconds(60), "during", "original_source");
    private static final WebMoveSearch.WebAnswer EMPTY = WebMoveSearch.WebAnswer.none(true);

    @Test
    void inWindowOfficialExplanationKeepsEarlierEvidenceOutOfAReplay() {
        var result = result(true, new Catalyst("Guidance", EARLY.id()), START);
        var visible = MovePresentation.resolve(result, null, false, true);
        assertThat(visible.source()).isEqualTo("official");
        assertThat(visible.timeline()).containsExactly(LATE, EARLY);
        assertThat(visible.calendar()).isEmpty();
        assertThat(visible.comparison().since()).isEqualTo(START);
    }

    @Test
    void lookbackCanKeepUncitedEarlierContextAndSelectOnlyTheChosenReleaseGroup() {
        var visible = MovePresentation.resolve(result(true, null, null), EMPTY, false, false);
        assertThat(visible.source()).isEqualTo("calendar");
        assertThat(visible.timeline()).containsExactly(LATE, EARLY, EARLIER);
        assertThat(visible.calendar()).extracting(Evidence::id).containsExactly("macro");
        assertThat(visible.comparison().since()).isEqualTo(RELEASE);
    }

    @Test
    void anUnavailableSearchOrSmallMoveKeepsTheSelectedWindow() {
        var unavailable = MovePresentation.resolve(result(true, null, null), WebMoveSearch.WebAnswer.none(false), false, false);
        var smallMove = MovePresentation.resolve(result(false, null, null), EMPTY, false, false);
        for (var visible : List.of(unavailable, smallMove)) {
            assertThat(visible.source()).isEqualTo("window");
            assertThat(visible.timeline()).containsExactly(LATE, EARLY);
            assertThat(visible.calendar()).isEmpty();
            assertThat(visible.comparison()).isNull();
            assertThat(visible.summary()).isEqualTo("Window summary");
        }
    }

    @Test
    void undatedWebCoverageKeepsTheWindowWhileDatedLookbackCoverageKeepsEarlierContext() {
        var result = result(true, new Catalyst("Earlier filing", EARLIER.id()), EARLIER.publishedAt());
        var citations = List.of(new WebMoveSearch.Source("News", "https://example.com/news"));
        var undated = MovePresentation.resolve(result, new WebMoveSearch.WebAnswer("Cause", citations, true), false, false);
        assertThat(undated.source()).isEqualTo("web");
        assertThat(undated.timeline()).containsExactly(LATE, EARLY);
        assertThat(undated.comparison()).isNull();
        assertThat(undated.summary()).isEqualTo("Window summary");

        var comparison = new ReturnComparison(RELEASE, List.of());
        var earlier = MovePresentation.resolve(result,
                new WebMoveSearch.WebAnswer("Cause", citations, true, RELEASE, comparison), false, false);
        assertThat(earlier.timeline()).containsExactly(LATE, EARLY, EARLIER);
        assertThat(earlier.comparison()).isSameAs(comparison);
        assertThat(earlier.calendar()).isEmpty();
    }

    private static final List<WebMoveSearch.Source> CITED = List.of(new WebMoveSearch.Source("News", "https://example.com/news"));

    @Test
    void anEarlierOfficialCatalystYieldsToInWindowWebCoverageButWinsAfterAnEmptySearch() {
        var result = result(true, new Catalyst("Earlier filing", EARLIER.id()), EARLIER.publishedAt());
        var web = new WebMoveSearch.WebAnswer("Cause in the window", CITED, true, START.plusSeconds(60), null);

        assertThat(MovePresentation.resolve(result, web, false, false).source()).isEqualTo("web");
        var afterEmptySearch = MovePresentation.resolve(result, EMPTY, false, false);
        assertThat(afterEmptySearch.source()).isEqualTo("official");
        assertThat(afterEmptySearch.timeline()).contains(EARLIER);
        assertThat(afterEmptySearch.summary()).isEqualTo("Official summary");
    }

    @Test
    void anEarlierOfficialCatalystIsNotShownForASmallMove() {
        // Below the 1% excursion nothing before the window may explain the move.
        var visible = MovePresentation.resolve(result(false, new Catalyst("Earlier filing", EARLIER.id()),
                EARLIER.publishedAt()), EMPTY, false, false);
        assertThat(visible.source()).isEqualTo("window");
        assertThat(visible.timeline()).doesNotContain(EARLIER);
        assertThat(visible.noCatalyst()).isTrue();
    }

    @Test
    void aProviderFailureFallsBackToTheWindowWithoutClaimingNoCatalyst() {
        var visible = MovePresentation.resolve(result(true, null, null), null, true, false);
        assertThat(visible.source()).isEqualTo("window");
        assertThat(visible.webFailed()).isTrue();
        assertThat(visible.noCatalyst()).isFalse();
        assertThat(visible.calendar()).isEmpty();
        assertThat(visible.timeline()).doesNotContain(EARLIER);
    }

    @Test
    void aReplayUsesTheCalendarWithoutAWebSearch() {
        var visible = MovePresentation.resolve(result(true, null, null), null, false, true);
        assertThat(visible.source()).isEqualTo("calendar");
        assertThat(visible.webAnswer()).isNull();
        assertThat(visible.calendar()).extracting(Evidence::id).containsExactly("macro");
        assertThat(visible.summary()).isEmpty();
    }

    @Test
    void judgedArticlesAppearOnlyInOfficialExplanationsAndTiesSortById() {
        var judged = evidence("judged", START.plusSeconds(120), "during", "explains_move");
        var twinA = evidence("twin-a", START.plusSeconds(300), "during", "original_source");
        var twinB = evidence("twin-b", START.plusSeconds(300), "during", "market_commentary");
        var base = result(true, null, null);
        var withJudged = new Explanation(base.ticker(), base.start(), base.end(), base.asOf(), base.summary(),
                List.of(new Catalyst("JEV cause", judged.id())), List.of(judged, twinB, twinA), base.priceMoves(),
                base.benchmarks(), null, true, List.of(), null, true, "Window summary",
                new ReturnComparison(judged.publishedAt(), List.of()), null, null);

        assertThat(MovePresentation.resolve(withJudged, null, false, true).timeline())
                .containsExactly(twinA, twinB, judged);
        var notOfficial = new Explanation(base.ticker(), base.start(), base.end(), base.asOf(), base.summary(),
                List.of(), List.of(judged, twinB, twinA), base.priceMoves(), base.benchmarks(), null, false, List.of(),
                null, false, "Window summary", null, null, null);
        assertThat(MovePresentation.resolve(notOfficial, EMPTY, false, false).timeline()).containsExactly(twinA, twinB);
    }

    private static Explanation result(boolean eligible, Catalyst catalyst, Instant catalystAt) {
        return new Explanation("NVDA", START, END, END, "Official summary",
                catalyst == null ? List.of() : List.of(catalyst),
                List.of(EARLY, EARLIER, LATE, evidence("macro", RELEASE, "before", "economic_release"),
                        evidence("other-release", RELEASE.minusSeconds(3600), "before", "economic_release")),
                List.of(), List.of("SPY", "SMH"), null, catalyst != null, List.of(), null, eligible,
                "Window summary", catalystAt == null ? null : new ReturnComparison(catalystAt, List.of()),
                eligible ? new ReturnComparison(RELEASE, List.of()) : null, null);
    }

    private static Evidence evidence(String id, Instant at, String timing, String status) {
        return new Evidence(id, "fixture", id, "https://example.com/" + id, at, at, timing, status,
                null, null, null, null, null, false);
    }
}
