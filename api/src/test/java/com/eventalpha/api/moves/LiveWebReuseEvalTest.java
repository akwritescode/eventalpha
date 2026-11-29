package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;

import com.jayway.jsonpath.JsonPath;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.List;
import java.util.Optional;
import java.util.Map;
import java.util.regex.Pattern;
import com.eventalpha.api.moves.WebMoveSearch.ReviewStatus;
import org.assertj.core.api.SoftAssertions;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.data.redis.core.StringRedisTemplate;

/** Live checks for the production cached-excerpt reviewer. */
class LiveWebReuseEvalTest {

    private static final List<Path> FILES = List.of(Path.of("../evals/move_explanations.json"),
            Path.of("../evals/article_judgments.json"));
    /** Share of true causes the reviewer must accept. Misses only cost a fresh web search. */
    static final double MIN_RECALL = 0.75;

    @Test
    @EnabledIfEnvironmentVariable(named = "EVENTALPHA_RUN_LIVE_MOVE_EVAL", matches = "1")
    void reviewerAcceptsOnlyExcerptsThatAttributeTheTargetMove() throws Exception {
        String key = System.getenv().getOrDefault("ANTHROPIC_API_KEY", "");
        assertThat(key).as("Anthropic API key").isNotBlank();
        String model = System.getenv().getOrDefault("EVENTALPHA_ASK_MODEL", "claude-haiku-5-5");
        int runs = Math.max(1, Integer.parseInt(System.getenv().getOrDefault("EVENTALPHA_LIVE_EVAL_RUNS", "1")));
        var web = new WebMoveSearch(key, model, org.mockito.Mockito.mock(StringRedisTemplate.class));
        System.out.printf("Reuse reviewer %s, runs=%d%n", model, runs);

        var checks = new SoftAssertions();
        var misses = new ArrayList<String>();
        var failures = new EnumMap<ReviewStatus, Integer>(ReviewStatus.class);
        int truePositives = 0, falsePositives = 0, falseNegatives = 0, trueNegatives = 0, wrongReason = 0;
        for (Path file : FILES) {
            List<Map<String, Object>> groups = JsonPath.parse(Files.readString(file)).read("$[?(@.articleJudgments)]");
            for (var group : groups) {
                var parsed = JsonPath.parse(group);
                String ticker = parsed.read("$.ticker");
                Instant start = OffsetDateTime.parse(parsed.<String>read("$.start")).toInstant();
                Instant end = OffsetDateTime.parse(parsed.<String>read("$.end")).toInstant();
                var percent = new BigDecimal(parsed.<Number>read("$.measuredReturn.percent").toString());
                var measured = new MoveRepository.PriceMove(ticker, BigDecimal.ONE, BigDecimal.ONE, percent,
                        OffsetDateTime.parse(parsed.<String>read("$.measuredReturn.start")).toInstant(),
                        OffsetDateTime.parse(parsed.<String>read("$.measuredReturn.end")).toInstant(), end);
                // Exactly what MoveController sends for an in-window lookup.
                String move = MoveController.describeMove(ticker, java.util.Optional.of(measured), start, end) + "."
                        + new MoveController.PublicationRange(start, end, false).describe();
                List<Map<String, Object>> articles = parsed.read("$.articleJudgments");
                for (var article : articles) {
                    String id = group.get("id") + "/" + article.get("id");
                    boolean expected = Boolean.TRUE.equals(article.get("explainsMove"));
                    var pattern = article.get("expectedReasonPattern") == null ? null
                            : Pattern.compile((String) article.get("expectedReasonPattern"), Pattern.CASE_INSENSITIVE);
                    var cited = new WebMoveSearch.CitedArticle(
                            new WebMoveSearch.Source("Fixture " + article.get("id"), "https://example.com/" + article.get("id")),
                            start.plusSeconds(60), (String) article.get("text"));
                    for (int run = 1; run <= runs; run++) {
                        String judgment = id + " run " + run;
                        var review = web.reviewArticles(move, List.of(cited));
                        if (!validJudgment(judgment, review, failures, checks)) continue;
                        var answer = review.answer();
                        boolean accepted = review.status() == ReviewStatus.ACCEPTED;
                        if (accepted && expected) truePositives++;
                        else if (accepted) falsePositives++;
                        else if (expected) falseNegatives++;
                        else trueNegatives++;
                        boolean reasonOk = !accepted || !expected || pattern.matcher(answer.get().answer()).find();
                        if (!reasonOk) wrongReason++;
                        System.out.printf("%s run %d expected=%s accepted=%s%s%n", id, run, expected, accepted,
                                answer.map(a -> " reason=" + a.answer()).orElse(""));
                        if (accepted && !expected) {
                            checks.fail("accepted a non-cause: %s run %d (%s)", id, run, answer.get().answer());
                        }
                        checks.assertThat(reasonOk).as("reuse reason for %s run %d", id, run).isTrue();
                        if (expected && !accepted) misses.add(id + " run " + run);
                    }
                }
            }
        }
        double recall = truePositives + falseNegatives == 0 ? 1 : (double) truePositives / (truePositives + falseNegatives);
        System.out.printf("reuse judgments=%d TP=%d FP=%d FN=%d TN=%d wrong-reason=%d recall=%.2f (minimum %.2f)%n",
                truePositives + falsePositives + falseNegatives + trueNegatives, truePositives, falsePositives,
                falseNegatives, trueNegatives, wrongReason, recall, MIN_RECALL);
        System.out.printf("reuse misses (fail-safe, a fresh search runs instead): %s%n",
                misses.isEmpty() ? "none" : String.join(", ", misses));
        checks.assertThat(recall).as("reuse recall over %d true-cause judgments", truePositives + falseNegatives)
                .isGreaterThanOrEqualTo(MIN_RECALL);
        scoreBatches(web, runs, failures, checks);
        System.out.printf("Reuse requests without a valid judgment: %s%n", failures);
        checks.assertAll();
    }

    private static boolean validJudgment(String id, WebMoveSearch.Review review, Map<ReviewStatus, Integer> failures,
                                         SoftAssertions checks) {
        if (review.status() == ReviewStatus.ACCEPTED || review.status() == ReviewStatus.REJECTED) return true;
        failures.merge(review.status(), 1, Integer::sum);
        checks.fail("%s did not produce a valid model judgment: %s", id, review.status());
        return false;
    }

    @Test
    void mixedBatchesReferenceKnownArticlesAndIncludeUndatedCoverage() throws Exception {
        var fixture = batchFixture();
        List<Map<String, Object>> batches = fixture.read("$.batches");
        assertThat(batches).hasSizeGreaterThanOrEqualTo(3);
        assertThat(batches).anyMatch(batch -> batch.get("expectedArticle") == null);
        boolean hasUndatedPositive = false;
        for (var batch : batches) {
            List<String> ids = JsonPath.parse(batch).read("$.articles");
            assertThat(ids).hasSizeBetween(2, 4).doesNotHaveDuplicates();
            for (String id : ids) assertThat(batchArticle(fixture, id).excerpt()).isNotBlank();
            if (batch.get("expectedArticle") instanceof String accepted) {
                assertThat(ids).contains(accepted);
                hasUndatedPositive |= batchArticle(fixture, accepted).publishedAt() == null;
            }
        }
        assertThat(hasUndatedPositive).isTrue();
    }

    private static com.jayway.jsonpath.DocumentContext batchFixture() throws Exception {
        return JsonPath.parse(Files.readString(Path.of("../evals/web_reuse_batches.json")));
    }

    private static WebMoveSearch.CitedArticle batchArticle(com.jayway.jsonpath.DocumentContext fixture, String id) {
        var entry = JsonPath.parse(fixture.<Map<String, Object>>read("$.articles['" + id + "']"));
        String publishedAt = entry.read("$.publishedAt");
        return new WebMoveSearch.CitedArticle(new WebMoveSearch.Source("Fixture " + id, "https://example.com/" + id),
                publishedAt == null ? null : OffsetDateTime.parse(publishedAt).toInstant(), entry.read("$.text"));
    }

    private static void scoreBatches(WebMoveSearch web, int runs, Map<ReviewStatus, Integer> failures,
                                     SoftAssertions checks) throws Exception {
        var fixture = batchFixture();
        String ticker = fixture.read("$.ticker");
        Instant start = OffsetDateTime.parse(fixture.<String>read("$.start")).toInstant();
        Instant end = OffsetDateTime.parse(fixture.<String>read("$.end")).toInstant();
        Instant lastClose = OffsetDateTime.parse(fixture.<String>read("$.measuredEnd")).toInstant();
        var measured = new MoveRepository.PriceMove(ticker, BigDecimal.ONE, BigDecimal.ONE,
                new BigDecimal(fixture.<Number>read("$.percent").toString()),
                OffsetDateTime.parse(fixture.<String>read("$.measuredStart")).toInstant(), lastClose, lastClose);
        String move = MoveController.describeMove(ticker, Optional.of(measured), start, end) + "."
                + new MoveController.PublicationRange(start, end, false).describe();

        List<Map<String, Object>> batches = fixture.read("$.batches");
        int passed = 0;
        for (var batch : batches) {
            List<String> ids = JsonPath.parse(batch).read("$.articles");
            var articles = ids.stream().map(id -> batchArticle(fixture, id)).toList();
            var expected = (String) batch.get("expectedArticle");
            for (int run = 1; run <= runs; run++) {
                String id = batch.get("id") + " run " + run;
                var review = web.reviewArticles(move, articles);
                if (!validJudgment(id, review, failures, checks)) continue;
                var answer = review.answer();
                var citation = answer.map(a -> a.sources().getFirst().url()).orElse(null);
                System.out.printf("Batch %s expected=%s status=%s citation=%s reason=%s%n",
                        id, expected, review.status(), citation, answer.map(WebMoveSearch.WebAnswer::answer).orElse(""));
                boolean correct = expected == null ? answer.isEmpty()
                        : answer.isPresent() && citation.equals(batchArticle(fixture, expected).source().url())
                        && Pattern.compile((String) batch.get("expectedReasonPattern"), Pattern.CASE_INSENSITIVE)
                                .matcher(answer.get().answer()).find()
                        && !Pattern.compile((String) batch.get("forbiddenReasonPattern"), Pattern.CASE_INSENSITIVE)
                                .matcher(answer.get().answer()).find();
                if (correct) passed++;
                checks.assertThat(correct).as("batch decision for %s", id).isTrue();
            }
        }
        System.out.printf("Reuse mixed batches: %d/%d passed%n", passed, batches.size() * runs);
    }
}
