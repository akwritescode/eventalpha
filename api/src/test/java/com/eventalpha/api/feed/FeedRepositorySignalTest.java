package com.eventalpha.api.feed;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Instant;
import java.time.LocalDate;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** Signal cards: legacy payloads keep the old components; spx_issuer_v2 payloads show news pressure and coverage. */
class FeedRepositorySignalTest {

    private static final JsonMapper JSON = JsonMapper.builder().build();
    private static final FeedRepository REPO = new FeedRepository(null, JSON);
    private static final LocalDate SESSION = LocalDate.of(2026, 11, 13);
    private static final Instant AT = Instant.parse("2026-11-13T21:45:00Z");

    private static JsonNode v2(double pressure, double tone, double coverage, String full) {
        return JSON.readTree("""
                {"methodology_version": "spx_issuer_v2",
                 "components": {"news_pressure": %s, "observed_news_tone": %s, "selected_universe_coverage": %s},
                 "coverage": {"covered_issuers": 2, "selected_issuers": 100, "selected_universe_coverage": %s,
                              "full_index_coverage": %s},
                 "counts": {"stories": 3},
                 "issuers": [{"company": "Apple", "stories": [
                     {"title": "Apple beats", "url": "https://a.com/x", "tickers": ["AAPL"],
                      "sentiment": "bullish", "sentiment_score": 0.6}]}],
                 "macro_next_session": [{"title": "CPI"}]}
                """.formatted(pressure, tone, coverage, coverage, full));
    }

    @Test
    void v2OvernightShowsPressureToneAndCoverageWithoutBreadth() {
        FeedItem item = REPO.signal("spx_overnight", SESSION, AT, 0.2, 0.25, v2(0.2, 0.8, 0.25, "null"));
        FeedItem.Signal s = item.signal();
        assertThat(s.components()).containsOnlyKeys("News pressure", "Observed news tone",
                FeedRepository.COVERAGE_COMPONENT);
        assertThat(s.components().get("News pressure")).isEqualTo(0.2);
        assertThat(s.components().get("Observed news tone")).isEqualTo(0.8);
        assertThat(s.components().get(FeedRepository.COVERAGE_COMPONENT)).isEqualTo(0.25);
        assertThat(s.confidence()).isEqualTo(0.25);
        assertThat(s.contributingEvents()).isEqualTo(3);
        assertThat(s.contributors()).extracting(FeedItem.Contributor::title).containsExactly("Apple beats");
        assertThat(item.title()).isEqualTo("SPX overnight news pressure · Bullish");
        assertThat(item.summary()).contains("2 of 100 selected issuers", "25% of selected-universe cap",
                "full-index coverage unknown", "next session: CPI", "not a forecast");
    }

    @Test
    void v2PremarketBearishWithValidatedFullIndexCoverage() {
        FeedItem item = REPO.signal("premarket", SESSION, AT, -0.3, 0.5, v2(-0.3, -0.6, 0.5, "0.4"));
        assertThat(item.title()).isEqualTo("SPX premarket news pressure · Bearish");
        assertThat(item.summary()).contains("40% of full-index cap").doesNotContain("next session");
        assertThat(item.signal().components()).doesNotContainKey("News tone");
    }

    @Test
    void v2ContributorsUseResolvedIssuerTickersNotRawArticleTickers() {
        // NVIDIA's CIK on an article tagged AAPL: the payload's story `tickers` are the resolved issuer's.
        JsonNode p = JSON.readTree("""
                {"methodology_version": "spx_issuer_v2", "components": {}, "coverage": {}, "counts": {"stories": 1},
                 "issuers": [{"company": "NVIDIA", "cik": "1045810", "tickers": ["NVDA"], "stories": [
                     {"title": "Nvidia item", "url": "https://n.com/x", "cik": "1045810", "tickers": ["NVDA"],
                      "article_cik": "0001045810", "article_tickers": ["AAPL", "ZZZZ"],
                      "sentiment": "bullish", "sentiment_score": 0.6}]}]}
                """);
        for (String type : new String[] {"spx_overnight", "premarket"}) {
            assertThat(REPO.signal(type, SESSION, AT, 0.3, 0.5, p).signal().contributors())
                    .extracting(FeedItem.Contributor::tickers)
                    .containsExactly(java.util.List.of("NVDA"));
        }
    }

    @Test
    void legacyPayloadsKeepTheirComponents() {
        JsonNode overnight = JSON.readTree("""
                {"universe_size": 100, "components": {"megacap_news": 0.5, "breadth": 0.1},
                 "counts": {"company_specific": 7, "megacap_articles": 2},
                 "megacap_news": [{"title": "Nvidia item", "tickers": ["NVDA"], "sentiment_score": 0.5}]}
                """);
        FeedItem.Signal s = REPO.signal("spx_overnight", SESSION, AT, 0.3, 0.4, overnight).signal();
        assertThat(s.components()).containsOnlyKeys("Top-100 news", "Breadth");
        assertThat(s.contributingEvents()).isEqualTo(7);

        JsonNode pm = JSON.readTree("""
                {"counts": {"material_articles": 4, "companies": 3}, "tickers": [{"title": "x", "tickers": ["AAPL"]}]}
                """);
        FeedItem item = REPO.signal("premarket", SESSION, AT, -0.2, 0.1, pm);
        assertThat(item.title()).isEqualTo("Premarket · 3 companies with material news");
        assertThat(item.signal().components()).containsOnlyKeys("News tone");
        assertThat(item.signal().components()).doesNotContainKey(FeedRepository.COVERAGE_COMPONENT);
    }
}
