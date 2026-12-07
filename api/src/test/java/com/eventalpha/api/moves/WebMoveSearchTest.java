package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;

import com.anthropic.models.messages.CitationsWebSearchResultLocation;
import com.anthropic.models.messages.TextBlock;
import com.anthropic.models.messages.TextCitation;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import org.junit.jupiter.api.Test;

class WebMoveSearchTest {

    @Test
    void archivesCitedExcerptsEvenWhenTheSearchReturnsNoCause() {
        var result = WebMoveSearch.parse(List.of(cited("NONE", "https://example.com/recap", "Price recap")));
        assertThat(result.answer()).isNull();
        assertThat(result.sources()).isEmpty();
        assertThat(result.articles()).extracting(article -> article.source().url())
                .containsExactly("https://example.com/recap");
    }

    @Test
    @SuppressWarnings("unchecked")
    void cachesArticleDetailsForSevenDaysAndKeysThemByTickerAndExcerpt() {
        var redis = org.mockito.Mockito.mock(org.springframework.data.redis.core.StringRedisTemplate.class);
        org.springframework.data.redis.core.ValueOperations<String, String> values =
                org.mockito.Mockito.mock(org.springframework.data.redis.core.ValueOperations.class);
        org.mockito.Mockito.when(redis.opsForValue()).thenReturn(values);
        var web = new WebMoveSearch("", "test", redis);
        var source = new WebMoveSearch.Source("Report", "https://example.com/report", "Demand slowed.", "bearish");
        var bare = new WebMoveSearch.Source(source.title(), source.url());
        var keys = org.mockito.ArgumentCaptor.forClass(String.class);
        var payload = org.mockito.ArgumentCaptor.forClass(String.class);

        assertThat(web.articleDetailsFor("CBRS", new WebMoveSearch.CitedArticle(source, null, "Demand slowed.")))
                .isEqualTo(source);
        org.mockito.Mockito.verify(values).setIfAbsent(keys.capture(), payload.capture(),
                org.mockito.ArgumentMatchers.eq(Duration.ofDays(7)));
        org.mockito.Mockito.when(values.get(keys.getValue())).thenReturn(payload.getValue());

        var article = new WebMoveSearch.CitedArticle(bare, null, "Demand slowed.");
        assertThat(web.articleDetailsFor("cbrs", article)).isEqualTo(source);
        assertThat(web.articleDetailsFor("NVDA", article)).isEqualTo(bare);
        assertThat(web.articleDetailsFor("CBRS", new WebMoveSearch.CitedArticle(bare, null, "Demand rose.")))
                .isEqualTo(bare);
    }

    @Test
    void countsOnlyACompletedExplicitNoneAsARejection() {
        var end = java.util.Optional.of(com.anthropic.models.messages.StopReason.END_TURN);
        var truncated = java.util.Optional.of(com.anthropic.models.messages.StopReason.MAX_TOKENS);
        assertThat(WebMoveSearch.reviewResponse(end, "NONE", List.of()).status())
                .isEqualTo(WebMoveSearch.ReviewStatus.REJECTED);
        assertThat(WebMoveSearch.reviewResponse(truncated, "NONE", List.of()).status())
                .isEqualTo(WebMoveSearch.ReviewStatus.TRUNCATED);
        assertThat(WebMoveSearch.reviewResponse(end, "Unparseable", List.of()).status())
                .isEqualTo(WebMoveSearch.ReviewStatus.INVALID_RESPONSE);
        assertThat(WebMoveSearch.reviewResponse(java.util.Optional.empty(), "NONE", List.of()).status())
                .isEqualTo(WebMoveSearch.ReviewStatus.INCOMPLETE);
    }

    @Test
    @SuppressWarnings("unchecked")
    void cachesCitedExcerptsForOverlappingWindowsAndRequiresADateForLookback() {
        var redis = org.mockito.Mockito.mock(org.springframework.data.redis.core.StringRedisTemplate.class);
        org.springframework.data.redis.core.ZSetOperations<String, String> index =
                org.mockito.Mockito.mock(org.springframework.data.redis.core.ZSetOperations.class);
        org.mockito.Mockito.when(redis.opsForZSet()).thenReturn(index);
        var web = new WebMoveSearch("", "test", redis);
        var answer = WebMoveSearch.parse(List.of(cited("Reports attributed the rise to guidance.",
                "https://example.com/report", "Guidance", "Shares rose after the guidance announcement on April 15.")));
        Instant start = Instant.parse("2025-04-15T14:00:00Z");
        Instant end = start.plusSeconds(3600);
        String key = "eventalpha:move-web-articles:v1:NVDA";
        web.rememberArticles("NVDA", answer, start, end);
        var saved = org.mockito.ArgumentCaptor.forClass(String.class);
        org.mockito.Mockito.verify(index).add(org.mockito.ArgumentMatchers.eq(key), saved.capture(),
                org.mockito.ArgumentMatchers.eq((double) end.toEpochMilli()));
        org.mockito.Mockito.when(index.reverseRangeByScore(org.mockito.ArgumentMatchers.eq(key),
                org.mockito.ArgumentMatchers.anyDouble(), org.mockito.ArgumentMatchers.anyDouble(),
                org.mockito.ArgumentMatchers.anyLong(), org.mockito.ArgumentMatchers.anyLong()))
                .thenReturn(Set.of(saved.getValue()));

        assertThat(web.cachedArticles("NVDA", start.plusSeconds(1800), end.plusSeconds(600), false))
                .containsExactlyElementsOf(answer.articles());
        assertThat(web.cachedArticles("NVDA", start.plusSeconds(1800), end.plusSeconds(600), true)).isEmpty();
        assertThat(web.cachedArticles("NVDA", end.plusSeconds(1), end.plusSeconds(600), false)).isEmpty();
    }

    private static TextBlock cited(String text, String url, String title) {
        return cited(text, url, title, "…");
    }

    private static TextBlock cited(String text, String url, String title, String excerpt) {
        var location = CitationsWebSearchResultLocation.builder().citedText(excerpt).encryptedIndex("x")
                .title(title).url(url).build();
        return TextBlock.builder().text(text).citations(List.of(TextCitation.ofWebSearchResultLocation(location))).build();
    }

    @Test
    void attachesPublicationTimeOnlyWhenTheSourceSupportsIt() {
        String answer = "PUBLISHED: 2026-11-26T11:00:00-05:00\nReports attributed the rally to a delivery update.";
        String url = "https://example.com/tesla";
        assertThat(WebMoveSearch.parse(List.of(cited(answer, url, "Deliveries", "Published Nov 26, 2026 at 11:00 AM EST")))
                .publishedAt()).isEqualTo(Instant.parse("2026-11-26T16:00:00Z"));
        assertThat(WebMoveSearch.parse(List.of(cited(answer, url, "Deliveries", "Published Nov. 26 at 11 a.m. ET")))
                .publishedAt()).isEqualTo(Instant.parse("2026-11-26T16:00:00Z"));
        assertThat(WebMoveSearch.parse(List.of(cited(answer, url, "Deliveries", "Published Nov 26, 2026 at 1:00 AM EST")))
                .publishedAt()).isNull();
        var noTime = WebMoveSearch.parse(List.of(cited(answer, url, "Deliveries")));
        assertThat(noTime.publishedAt()).isNull();
        assertThat(noTime.answer()).isEqualTo("Reports attributed the rally to a delivery update.");
    }

    private static TextBlock plain(String text) {
        return TextBlock.builder().text(text).citations(List.of()).build();
    }

    @Test
    void reusedArticleRequiresAGroundedQuoteAndRetainsItsOwnCitation() {
        var source = new WebMoveSearch.Source("Delivery report", "https://example.com/deliveries");
        var article = new WebMoveSearch.CitedArticle(source, null, "The stock rose after the delivery announcement.");
        assertThat(WebMoveSearch.reusedAnswer("1\nReports attributed the rally to deliveries.\nThe stock rose after the delivery announcement.",
                List.of(article))).hasValueSatisfying(answer -> {
                    assertThat(answer.sources()).containsExactly(source);
                    assertThat(answer.publishedAt()).isNull();
                });
        assertThat(WebMoveSearch.reusedAnswer("1\nReports cited tariffs.\nThe stock rose after tariffs.", List.of(article)))
                .isEmpty();
    }

    @Test
    void reusedArticleRejectsNoneMalformedAndOutOfRangeReviews() {
        var article = new WebMoveSearch.CitedArticle(new WebMoveSearch.Source("Report", "https://example.com/r"), null,
                "The stock rose after the delivery announcement.");
        for (String review : new String[] {
                "NONE",
                "1\nReports attributed the rally to deliveries.", // no quote line
                "2\nReports attributed the rally to deliveries.\nThe stock rose after the delivery announcement.",
                "5\nReports attributed the rally to deliveries.\nThe stock rose after the delivery announcement.",
                "one\nReports attributed the rally to deliveries.\nThe stock rose after the delivery announcement.",
                "1\n\nThe stock rose after the delivery announcement."}) {
            assertThat(WebMoveSearch.reusedAnswer(review, List.of(article))).as(review).isEmpty();
        }
    }

    @Test
    void aQuotedSupportingLineStillMatchesTheExcerpt() {
        var article = new WebMoveSearch.CitedArticle(new WebMoveSearch.Source("Report", "https://example.com/r"), null,
                "XQZR jumped about 6% after the company won a multiyear contract.");
        for (String quote : new String[] {
                "\"XQZR jumped about 6% after the company won a multiyear contract.\"",
                "“XQZR jumped about 6% after the company won a multiyear contract.”"}) {
            assertThat(WebMoveSearch.reusedAnswer("1\nReports attributed the jump to a contract win.\n" + quote,
                    List.of(article))).as(quote).isPresent();
        }
        // Stripping quotation marks never makes an unsupported quote pass.
        assertThat(WebMoveSearch.reusedAnswer("1\nReports cited tariffs.\n\"XQZR jumped after tariffs.\"", List.of(article)))
                .isEmpty();
    }

    @Test
    void reviewingWithoutAClientOrArticlesNeverCallsAModel() {
        var web = new WebMoveSearch("", "test", null);
        var article = new WebMoveSearch.CitedArticle(new WebMoveSearch.Source("Report", "https://example.com/r"), null, "x");
        assertThat(web.reviewArticles("SPY rose", List.of(article)).status()).isEqualTo(WebMoveSearch.ReviewStatus.UNAVAILABLE);
        assertThat(web.reviewArticles("SPY rose", List.of()).status()).isEqualTo(WebMoveSearch.ReviewStatus.UNAVAILABLE);
    }

    @Test
    void keepsACitedAnswerWithItsSources() {
        var answer = WebMoveSearch.parse(List.of(plain("Reports said "),
                cited("chipmakers rebounded after the tariff delay.", "https://example.com/a", "Chips rebound"),
                cited(" Bond yields also eased.", "https://example.com/b", "Yields ease")));
        assertThat(answer.answer()).isEqualTo("Reports said chipmakers rebounded after the tariff delay. Bond yields also eased.");
        assertThat(answer.sources()).extracting(WebMoveSearch.Source::url)
                .containsExactly("https://example.com/a", "https://example.com/b");
    }

    @Test
    void noneOrUncitedAnswersCountAsNothingFound() {
        assertThat(WebMoveSearch.parse(List.of(plain("**NONE.** The sources describe the rebound without a trigger.")))
                .answer()).isNull();
        assertThat(WebMoveSearch.parse(List.of(cited("NONE", "https://example.com/a", "Recap"))).answer()).isNull();
        assertThat(WebMoveSearch.parse(List.of(plain("Stocks rose because of the Fed."))).answer()).isNull(); // no citation
        assertThat(WebMoveSearch.parse(List.of(cited("Stocks rose because of the Fed.", "file:///tmp/report", "Report")))
                .answer()).isNull();
    }

    @Test
    void dropsSentencesAboutTheModelOrItsTimestampChecks() {
        String text = "Reports said Bloom Energy rose after a Bloomberg report that SpaceX plans to use its fuel-cell "
                + "systems. The source doesn't state a timezone for its 04:04 PM timestamp, so I can't give a verified "
                + "ISO time. Reports cover the full-session gain, not the 3:41 PM to 4:00 PM ET move. "
                + "The sources don't quantify it, so this is an inference from the late-session timing.";
        assertThat(WebMoveSearch.parse(List.of(cited(text, "https://example.com/be", "Bloom"))).answer())
                .isEqualTo("Reports said Bloom Energy rose after a Bloomberg report that SpaceX plans to use its "
                        + "fuel-cell systems. Reports cover the full-session gain, not the 3:41 PM to 4:00 PM ET move.");
        assertThat(WebMoveSearch.readerFacing("Reports said U.S. Steel rose on the deal. My search found nothing else."))
                .isEqualTo("Reports said U.S. Steel rose on the deal.");
        assertThat(WebMoveSearch.readerFacing("Reports said the Yahoo Finance article's timestamp falls outside the "
                + "publication window.")).isEmpty();
        assertThat(WebMoveSearch.parse(List.of(cited("I can't verify the timestamp.", "https://example.com/x", "X")))
                .answer()).isNull();
    }

    @Test
    void keepsClinicalAndCertificationCausesWhileTrimmingProcessClauses() {
        String text = "Reports said shares rose after favorable Phase I trial results, though I couldn’t verify "
                + "the timestamp. Reports also cited ISO certification, but the article doesn't specify a time zone. "
                + "No other sources turned up in the search.";
        assertThat(WebMoveSearch.parse(List.of(cited(text, "https://example.com/report", "Report"))).answer())
                .isEqualTo("Reports said shares rose after favorable Phase I trial results. "
                        + "Reports also cited ISO certification.");
    }

    @Test
    void keepsReportedCausesBeforeSearchAndTimestampClauses() {
        assertThat(WebMoveSearch.readerFacing(
                "Reports said BE rose on the SpaceX deal, so I couldn't confirm the exact time."))
                .isEqualTo("Reports said BE rose on the SpaceX deal.");
        assertThat(WebMoveSearch.readerFacing("Bloomberg attributed the jump to Huang's return, and other outlets "
                + "agreed, but that Yahoo article's timestamp falls outside the publication window."))
                .isEqualTo("Bloomberg attributed the jump to Huang's return, and other outlets agreed.");
        assertThat(WebMoveSearch.readerFacing(
                "I found reports that shares rose on the deal; I found no other coverage."))
                .isEqualTo("Reports said shares rose on the deal.");
        assertThat(WebMoveSearch.readerFacing("No other coverage was available. I searched several outlets."))
                .isEmpty();
    }

    @Test
    void keepsAnalystsReasoningReportedByTheSource() {
        String text = "Reports said analysts inferred from the timing of the Fed remarks that cuts were coming.";
        assertThat(WebMoveSearch.parse(List.of(cited(text, "https://example.com/report", "Report"))).answer())
                .isEqualTo(text);
    }

    @Test
    void dropsCausalClaimsTheAnswerAdmitsAreInferredFromTiming() {
        String text = "The deal drove the rally, but that connection is inferred from the timing.";
        assertThat(WebMoveSearch.parse(List.of(cited(text, "https://example.com/report", "Report"))).answer()).isNull();
    }

    @Test
    void attachesDetailsOnlyToCitedUrls() {
        String url = "https://example.com/report";
        String text = "Reports said the stock fell on weaker demand.\n"
                + "ARTICLE: " + url + " | bearish | The company's biggest customer reported weaker demand.\n"
                + "ARTICLE: https://example.com/other | bullish | Uncited article.";
        var result = WebMoveSearch.parse(List.of(cited(text, url, "Report")));
        assertThat(result.answer()).isEqualTo("Reports said the stock fell on weaker demand.");
        assertThat(result.sources()).containsExactly(new WebMoveSearch.Source("Report", url,
                "The company's biggest customer reported weaker demand.", "bearish"));
    }

    @Test
    void stripsDetailLinesThatAreIndentedNumberedOrRunOn() {
        String url = "https://example.com/report";
        String text = "Reports said the stock fell on weaker demand. article: " + url
                + " | Bearish | The biggest customer cut orders.\n  2. ARTICLE: <" + url + "> | bullish | Duplicate.";
        var result = WebMoveSearch.parse(List.of(cited(text, url, "Report")));
        assertThat(result.answer()).isEqualTo("Reports said the stock fell on weaker demand.");
        assertThat(result.sources()).containsExactly(
                new WebMoveSearch.Source("Report", url, "The biggest customer cut orders.", "bearish"));
        // Prose that merely mentions an article is not a detail line.
        String prose = "Reports said the Reuters article: shares fell on weaker demand.";
        assertThat(WebMoveSearch.parse(List.of(cited(prose, url, "Report"))).answer()).isEqualTo(prose);
    }

    @Test
    void reusedAnswerAttachesDetailsToTheChosenArticleWithoutAUrl() {
        var article = new WebMoveSearch.CitedArticle(new WebMoveSearch.Source("Demand report", "https://example.com/d"),
                null, "Shares fell after the company said its biggest customer cut orders on Monday.");
        String response = "1\nReports said shares fell after the biggest customer cut orders.\n"
                + "\"Shares fell after the company said its biggest customer cut orders\"\n"
                + "4. ARTICLE: 1 | bearish | The biggest customer cut orders.";
        var answer = WebMoveSearch.reusedAnswer(response, List.of(article)).orElseThrow();
        assertThat(answer.sources()).containsExactly(new WebMoveSearch.Source("Demand report", "https://example.com/d",
                "The biggest customer cut orders.", "bearish"));
        String inline = "1\nReports said shares fell after the biggest customer cut orders.\n"
                + "Shares fell after the company said its biggest customer cut orders ARTICLE: 1 | bearish | Orders cut.";
        assertThat(WebMoveSearch.reusedAnswer(inline, List.of(article))).isPresent();
    }

    @Test
    void nonethelessIsNotTheNoneSentinel() {
        String text = "Nonetheless, reports said the tariff delay drove the rebound.";
        assertThat(WebMoveSearch.parse(List.of(cited(text, "https://example.com/a", "Report"))).answer())
                .isEqualTo(text);
    }

    @Test
    void requestUsesTheBasicWebSearchToolAndTheMoveAsData() {
        var params = WebMoveSearch.params("claude-haiku-5-5", "SPY rose 2.1% between 12:00 PM and 2:00 PM ET");
        assertThat(params.tools().orElseThrow()).hasSize(1);
        assertThat(params.messages().getFirst().content().asString())
                .isEqualTo("<move>SPY rose 2.1% between 12:00 PM and 2:00 PM ET</move>");
    }
}
