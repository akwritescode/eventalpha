package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.mock.web.MockHttpServletRequest;

class MoveControllerTest {

    private static final OffsetDateTime START = OffsetDateTime.parse("2025-04-15T10:00:00-04:00");
    private static final OffsetDateTime END = START.plusHours(1);
    private final WebMoveSearch web = mock(WebMoveSearch.class);
    private final MoveRepository repo = mock(MoveRepository.class);
    private final MoveController controller = new MoveController(repo, web, 1);
    private final MockHttpServletRequest request = new MockHttpServletRequest();

    @Test
    void cachedAnswersBypassThePerIpLimit() {
        var cached = new WebMoveSearch.WebAnswer("Reports attributed the move to the announcement.",
                List.of(new WebMoveSearch.Source("Report", "https://example.com/report")), true);
        when(web.available()).thenReturn(true);
        when(web.search(anyString(), anyString())).thenReturn(WebMoveSearch.WebAnswer.none(true));
        when(web.cachedAnswer(anyString(), anyString()))
                .thenReturn(Optional.of(cached), Optional.empty(), Optional.empty(), Optional.of(cached));

        assertThat(controller.webSearch("SPY", START, END, false, request).getBody().data()).isEqualTo(cached);
        assertThat(controller.webSearch("SPY", START, END, false, request).getStatusCode()).isEqualTo(HttpStatus.OK);
        var limited = controller.webSearch("SPY", START, END, false, request);
        assertThat(limited.getStatusCode()).isEqualTo(HttpStatus.TOO_MANY_REQUESTS);
        assertThat(Long.parseLong(limited.getHeaders().getFirst("Retry-After"))).isPositive();
        assertThat(controller.webSearch("SPY", START, END, false, request).getBody().data()).isEqualTo(cached);
        verify(web, times(1)).search(anyString(), anyString());
    }

    @Test
    void providerFailureIsDistinctFromDisabledSearch() {
        var disabled = controller.webSearch("SPY", START, END, false, request);
        assertThat(disabled.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(disabled.getBody().data().available()).isFalse();

        when(web.available()).thenReturn(true);
        when(web.search(anyString(), anyString())).thenReturn(WebMoveSearch.WebAnswer.none(false));
        assertThat(controller.webSearch("SPY", START, END, false, request).getStatusCode())
                .isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
    }

    @Test
    void anOverlappingWindowCanUseAReviewedArticleWithoutSearchingTheWebAgain() {
        var secondStart = START.plusMinutes(15);
        var secondEnd = END.plusMinutes(15);
        Instant published = START.plusMinutes(30).toInstant();
        var article = new WebMoveSearch.WebAnswer("Coverage attributed the move to guidance.",
                List.of(new WebMoveSearch.Source("Report", "https://example.com/report")), true, published, null);
        when(web.available()).thenReturn(true);
        when(web.search(anyString(), anyString())).thenReturn(article);
        var eqStart = secondStart.toInstant();
        var eqEnd = secondEnd.toInstant();
        when(web.reuseArticles(org.mockito.ArgumentMatchers.eq("NVDA"), anyString(), anyString(),
                org.mockito.ArgumentMatchers.eq(eqStart), org.mockito.ArgumentMatchers.eq(eqEnd),
                org.mockito.ArgumentMatchers.eq(false))).thenReturn(Optional.of(article));
        var service = new MoveController(repo, web, 5);

        assertThat(service.webSearch("NVDA", START, END, false, request).getBody().data().answer()).isEqualTo(article.answer());
        assertThat(service.webSearch("NVDA", secondStart, secondEnd, false, request).getBody().data().answer())
                .isEqualTo(article.answer());
        verify(web).rememberArticles("NVDA", article, START.toInstant(), END.toInstant());
        verify(web, times(1)).search(anyString(), anyString());
    }

    @Test
    void expandsOnlyAfterAnEmptyInWindowSearchAndKeepsTheArticleAnchor() {
        Instant floor = START.minusDays(3).toInstant();
        Instant published = START.minusHours(2).toInstant();
        var report = new WebMoveSearch.WebAnswer("Coverage attributed the move to guidance.",
                List.of(new WebMoveSearch.Source("Report", "https://example.com/report")), true, published, null);
        var comparison = new MoveRepository.ReturnComparison(published, List.of());
        when(web.available()).thenReturn(true);
        when(repo.searchPath(org.mockito.ArgumentMatchers.eq("TSLA"), org.mockito.ArgumentMatchers.eq(START.toInstant()),
                org.mockito.ArgumentMatchers.eq(END.toInstant()), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.eq(Optional.empty()))).thenReturn(Optional.of(new MoveRepository.SearchPath(true, null, null)));
        when(repo.lookbackFloor(START.toInstant())).thenReturn(floor);
        when(repo.returnsSince(org.mockito.ArgumentMatchers.eq("TSLA"), org.mockito.ArgumentMatchers.eq(published),
                org.mockito.ArgumentMatchers.eq(END.toInstant()), org.mockito.ArgumentMatchers.any())).thenReturn(comparison);
        when(web.search(anyString(), org.mockito.ArgumentMatchers.contains("(inclusive)")))
                .thenReturn(WebMoveSearch.WebAnswer.none(true));
        when(web.search(anyString(), org.mockito.ArgumentMatchers.contains("(end exclusive)"))).thenReturn(report);

        var result = controller.webSearch("TSLA", START, END, false, request).getBody().data();
        assertThat(result.comparison()).isEqualTo(comparison);
        var order = org.mockito.Mockito.inOrder(web);
        order.verify(web).search(anyString(), org.mockito.ArgumentMatchers.contains(START.toInstant() + " through " + END.toInstant()));
        order.verify(web).search(anyString(), org.mockito.ArgumentMatchers.contains(floor + " through " + START.toInstant()));
    }

    @Test
    void inWindowOnlyRejectsAnEarlierArticleAndDoesNotExpand() {
        when(web.available()).thenReturn(true);
        when(repo.searchPath(org.mockito.ArgumentMatchers.eq("TSLA"), org.mockito.ArgumentMatchers.eq(START.toInstant()),
                org.mockito.ArgumentMatchers.eq(END.toInstant()), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.eq(Optional.empty()))).thenReturn(Optional.of(new MoveRepository.SearchPath(true, null, null)));
        when(web.search(anyString(), anyString())).thenReturn(new WebMoveSearch.WebAnswer("Earlier coverage.",
                List.of(new WebMoveSearch.Source("Report", "https://example.com/report")), true,
                START.minusSeconds(1).toInstant(), null));

        assertThat(controller.webSearch("TSLA", START, END, true, request).getBody().data().answer()).isNull();
        verify(web, times(1)).search(anyString(), org.mockito.ArgumentMatchers.contains("(inclusive)"));
    }

    private static MoveRepository.Explanation explanation(boolean found) {
        Instant start = START.toInstant();
        Instant end = END.toInstant();
        return new MoveRepository.Explanation("SPY", start, end, end, found ? "Official summary" : "Window summary",
                found ? List.of(new MoveRepository.Catalyst("Filing", "article:1")) : List.of(), List.of(), List.of(),
                List.of("SPY"), null, found, List.of(), null, false, "Window summary",
                found ? new MoveRepository.ReturnComparison(start, List.of()) : null, null, null);
    }

    private void explanationIs(boolean found) {
        when(repo.explain(org.mockito.ArgumentMatchers.anyString(), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyBoolean()))
                .thenReturn(com.eventalpha.api.common.ApiResponse.of(explanation(found), null));
    }

    @Test
    void aResolvedReplayNeverSearchesTheWeb() {
        when(web.available()).thenReturn(true);
        explanationIs(false);
        var response = controller.explain("SPY", START, END, END, true, request).data();
        assertThat(response.presentation().source()).isEqualTo("window");
        org.mockito.Mockito.verifyNoInteractions(web);
    }

    @Test
    void aResolvedExplanationWithAnInWindowCatalystDoesNotSearch() {
        when(web.available()).thenReturn(true);
        explanationIs(true);
        var response = controller.explain("SPY", START, END, null, true, request).data();
        assertThat(response.presentation().source()).isEqualTo("official");
        assertThat(response.presentation().summary()).isEqualTo("Official summary");
        org.mockito.Mockito.verify(web, org.mockito.Mockito.never()).search(anyString(), anyString());
    }

    @Test
    void aRateLimitedResolvedSearchIsAFailureNotAMissingCatalyst() {
        when(web.available()).thenReturn(true);
        when(web.cachedAnswer(anyString(), anyString())).thenReturn(Optional.empty());
        when(web.reuseArticles(anyString(), anyString(), anyString(), org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.anyBoolean())).thenReturn(Optional.empty());
        when(web.search(anyString(), anyString())).thenReturn(WebMoveSearch.WebAnswer.none(true));
        explanationIs(false);

        var first = controller.explain("SPY", START, END, null, true, request).data().presentation();
        assertThat(first.webFailed()).isFalse();
        assertThat(first.noCatalyst()).isTrue();
        var limited = controller.explain("SPY", START, END, null, true, request).data().presentation(); // limit is 1/min
        assertThat(limited.webFailed()).isTrue();
        assertThat(limited.noCatalyst()).isFalse();
        verify(web, times(1)).search(anyString(), anyString());
    }

    @Test
    void aGapIsDescribedFromTheLastPriceBeforeTheWindow() {
        Instant open = Instant.parse("2026-11-25T14:30:00Z");
        Instant end = Instant.parse("2026-11-25T16:16:00Z");
        var gap = new MoveRepository.PriceMove("SPY", new java.math.BigDecimal("718.79"), new java.math.BigDecimal("697.89"),
                new java.math.BigDecimal("-2.9077"), Instant.parse("2026-11-24T21:00:00Z"), end, end);
        assertThat(MoveController.describeMove("SPY", Optional.of(gap), open, end)).isEqualTo(
                "SPY fell 2.9% from its last price before the window, at 4:00 PM ET on Tuesday, Nov 24, 2026, to 11:16 AM"
                        + " ET (window starting Wednesday, Nov 25, 2026, ending Wednesday, Nov 25, 2026). The change includes"
                        + " any gap at the open, so a cause released before the window can explain it");

        var intraday = new MoveRepository.PriceMove("SPY", java.math.BigDecimal.ONE, java.math.BigDecimal.ONE,
                new java.math.BigDecimal("2.1026"), open, end, end);
        assertThat(MoveController.describeMove("SPY", Optional.of(intraday), open, end)).isEqualTo(
                "SPY rose 2.1% between 9:30 AM and 11:16 AM ET (window starting Wednesday, Nov 25, 2026, ending Wednesday,"
                        + " Nov 25, 2026)");
        assertThat(MoveController.describeMove("SPY", Optional.empty(), open, end))
                .startsWith("SPY has no measured price change available between 9:30 AM and 11:16 AM ET");
    }

    @Test
    void thePromptKeepsTheLastTradingCloseSeparateFromTheRequestedSearchEnd() {
        Instant start = Instant.parse("2026-11-27T14:30:00Z");
        Instant close = Instant.parse("2026-11-27T18:00:00Z");
        Instant end = Instant.parse("2026-11-28T17:00:00Z");
        var move = new MoveRepository.PriceMove("NVDA", BigDecimal.valueOf(100), BigDecimal.valueOf(106),
                BigDecimal.valueOf(6), Instant.parse("2026-11-25T21:00:00Z"), close, close);
        assertThat(MoveController.describeMove("NVDA", Optional.of(move), start, end))
                .contains("to 1:00 PM ET on Friday, Nov 27, 2026, the last available close")
                .contains("ending Saturday, Nov 28, 2026")
                .doesNotContain("to 12:00 PM");
        assertThat(new MoveController.PublicationRange(start, end, false).describe()).contains(end.toString());
    }
}
