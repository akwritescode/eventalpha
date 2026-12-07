package com.eventalpha.api.moves;

import java.time.Instant;
import java.util.List;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.datasource.SingleConnectionDataSource;

import static org.assertj.core.api.Assertions.assertThat;

public final class WebArticleArchiveFixture {
    private WebArticleArchiveFixture() {}

    public static void verify(JdbcTemplate jdbc) throws Exception {
        var published = Instant.parse("2026-12-04T15:00:00Z");
        var start = published.minusSeconds(3600);
        var end = published.plusSeconds(3600);
        var source = new WebMoveSearch.Source("Demand report", "https://example.com/archive-report",
                "Demand slowed.", "bearish");
        var article = new WebMoveSearch.CitedArticle(source, published, "The company reported lower demand.");
        var answer = new WebMoveSearch.WebAnswer("Reports attributed the decline to weaker demand.",
                List.of(source), true, published, null);
        var key = "ARCHIVE:" + start.getEpochSecond() + ":" + end.getEpochSecond();
        try (var connection = jdbc.getDataSource().getConnection()) {
            connection.setReadOnly(true);
            var borrowed = new JdbcTemplate(new SingleConnectionDataSource(connection, true));
            new WebArticleArchive(borrowed).save(key, "Move prompt", "test-model", "review_accepted",
                    List.of(article), answer);
            assertThat(connection.isReadOnly()).isTrue();
            boolean selected = JdbcClient.create(borrowed).sql("""
                    SELECT batch_id, candidate_number, window_start, window_end, published_at, excerpt,
                           claude_summary, claude_sentiment, selected, jev_attempts
                    FROM web_article_observations WHERE ticker = 'ARCHIVE'
                    """).query((rs, row) -> {
                assertThat(rs.getObject("batch_id", java.util.UUID.class)).isNotNull();
                assertThat(rs.getInt("candidate_number")).isEqualTo(1);
                assertThat(rs.getTimestamp("window_start").toInstant()).isEqualTo(start);
                assertThat(rs.getTimestamp("window_end").toInstant()).isEqualTo(end);
                assertThat(rs.getTimestamp("published_at").toInstant()).isEqualTo(published);
                assertThat(rs.getString("excerpt")).isEqualTo(article.excerpt());
                assertThat(rs.getString("claude_summary")).isEqualTo(source.summary());
                assertThat(rs.getString("claude_sentiment")).isEqualTo(source.sentiment());
                assertThat(rs.getInt("jev_attempts")).isZero();
                return rs.getBoolean("selected");
            }).single();
            assertThat(selected).isTrue();
        } finally {
            jdbc.update("DELETE FROM web_article_observations WHERE ticker = 'ARCHIVE'");
        }
    }
}
