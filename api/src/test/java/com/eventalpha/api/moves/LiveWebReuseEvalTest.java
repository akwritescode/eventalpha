package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;

import com.jayway.jsonpath.JsonPath;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;
import org.assertj.core.api.SoftAssertions;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.data.redis.core.StringRedisTemplate;

/**
 * Grades the reviewer that decides whether a cached web excerpt can explain a new, overlapping
 * window (WebMoveSearch.reviewArticles). Each labelled article from the article-level evals is
 * offered alone, as a cached excerpt with a verified publication time inside the window, with the
 * move described exactly as MoveController describes it to the reviewer.
 *
 * A rejection is fail-safe: the controller then runs a fresh web search, so a miss costs a search,
 * never a wrong answer. Accepting a non-cause would show users a wrong explanation. So any false
 * positive or wrong reason fails the eval, while misses fail it only when recall drops below
 * {@link #MIN_RECALL}. Opt-in like the other live evals: EVENTALPHA_RUN_LIVE_MOVE_EVAL=1.
 */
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
        var misses = new java.util.ArrayList<String>();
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
                        var answer = web.reviewArticles(move, List.of(cited));
                        boolean accepted = answer.isPresent();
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
        checks.assertAll();
    }
}
