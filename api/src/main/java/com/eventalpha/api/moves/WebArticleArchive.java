package com.eventalpha.api.moves;

import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.ConnectionCallback;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.namedparam.MapSqlParameterSource;
import org.springframework.jdbc.core.namedparam.NamedParameterJdbcTemplate;
import org.springframework.jdbc.datasource.SingleConnectionDataSource;
import org.springframework.stereotype.Component;

@Component
class WebArticleArchive {
    private static final Logger log = LoggerFactory.getLogger(WebArticleArchive.class);
    private final JdbcTemplate jdbc;

    WebArticleArchive(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    void save(String windowKey, String prompt, String model, String status,
              List<WebMoveSearch.CitedArticle> articles, WebMoveSearch.WebAnswer answer) {
        if (articles.isEmpty()) return;
        try {
            var window = windowKey.split(":", 3);
            var start = Timestamp.from(Instant.ofEpochSecond(Long.parseLong(window[1])));
            var end = Timestamp.from(Instant.ofEpochSecond(Long.parseLong(window[2])));
            var batch = UUID.randomUUID();
            var rows = new MapSqlParameterSource[articles.size()];
            for (int i = 0; i < articles.size(); i++) {
                var article = articles.get(i);
                var source = article.source();
                var selected = answer == null || answer.answer() == null ? null : answer.sources().stream()
                        .filter(s -> s.url().equals(article.source().url())).findFirst().orElse(null);
                if (selected != null) source = selected;
                rows[i] = new MapSqlParameterSource()
                        .addValue("batch", batch).addValue("position", i + 1).addValue("ticker", window[0])
                        .addValue("url", source.url()).addValue("title", source.title())
                        .addValue("excerpt", article.excerpt()).addValue("published",
                                article.publishedAt() == null ? null : Timestamp.from(article.publishedAt()))
                        .addValue("start", start).addValue("end", end).addValue("prompt", prompt)
                        .addValue("model", model).addValue("summary", source.summary())
                        .addValue("sentiment", source.sentiment())
                        .addValue("answer", answer == null ? null : answer.answer())
                        .addValue("status", status).addValue("selected", selected != null);
            }
            jdbc.execute((ConnectionCallback<Void>) connection -> {
                boolean readOnly = connection.isReadOnly();
                if (readOnly) connection.setReadOnly(false);
                try {
                    // This archive write is the only operation on this borrowed connection.
                    var writer = new NamedParameterJdbcTemplate(new SingleConnectionDataSource(connection, true));
                    writer.batchUpdate("""
                    INSERT INTO web_article_observations (
                        batch_id, candidate_number, ticker, source_url, title, excerpt, published_at,
                        window_start, window_end, move_prompt, claude_model, claude_summary, claude_sentiment,
                        claude_answer, review_status, selected
                    ) VALUES (
                        :batch, :position, :ticker, :url, :title, :excerpt, :published,
                        :start, :end, :prompt, :model, :summary, :sentiment, :answer, :status, :selected
                    )
                            """, rows);
                } finally {
                    if (readOnly) connection.setReadOnly(true);
                }
                return null;
            });
        } catch (RuntimeException e) {
            log.warn("Web article archive write failed: {}", e.getClass().getSimpleName());
        }
    }
}
