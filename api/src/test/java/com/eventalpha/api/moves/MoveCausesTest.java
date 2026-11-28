package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.contains;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.eventalpha.api.moves.JevClient.Direction;
import com.eventalpha.api.moves.MoveCauses.Candidate;
import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.OptionalDouble;
import java.util.concurrent.ConcurrentHashMap;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;

class MoveCausesTest {

    private final JevClient jev = mock(JevClient.class);
    private final CauseSummarizer summarizer = mock(CauseSummarizer.class);
    private final Map<String, String> cache = new ConcurrentHashMap<>();
    private MoveCauses causes;

    private static final Instant START = Instant.parse("2026-11-25T17:00:00Z");
    private static final Instant END = Instant.parse("2026-11-25T19:00:00Z");

    private static final MoveCauses.MeasuredReturn MEASURED =
            new MoveCauses.MeasuredReturn(START.minusSeconds(60), END.minusSeconds(60), new BigDecimal("2.13"));

    private static final Candidate RALLY = new Candidate("article:1", "Chip stocks rally at midday",
            "Shares rebounded after the Commerce Department delayed the chip tariffs.", "h1");

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() {
        var redis = mock(StringRedisTemplate.class);
        ValueOperations<String, String> ops = mock(ValueOperations.class);
        when(redis.opsForValue()).thenReturn(ops);
        when(ops.get(anyString())).thenAnswer(i -> cache.get(i.<String>getArgument(0)));
        org.mockito.Mockito.doAnswer(i -> cache.put(i.getArgument(0), i.getArgument(1)))
                .when(ops).set(anyString(), anyString(), any(Duration.class));
        when(jev.available()).thenReturn(true);
        causes = new MoveCauses(jev, summarizer, redis);
    }

    @Test
    void titleAndBodyGoToJevAndOnlyAtLeastPointSixCounts() {
        when(jev.explainsMove(contains("delayed the chip tariffs"), any())).thenReturn(OptionalDouble.of(0.59));
        assertThat(causes.judge("SPY", START, END, MEASURED, List.of(RALLY))).isEmpty();
        verify(summarizer, never()).reason(anyString(), anyString(), anyString());

        cache.clear();
        when(jev.explainsMove(anyString(), any())).thenReturn(OptionalDouble.of(0.6));
        when(summarizer.reason(anyString(), anyString(), anyString()))
                .thenReturn(Optional.of("the Commerce Department delaying the chip tariffs"));
        assertThat(causes.judge("SPY", START, END, MEASURED, List.of(RALLY))).singleElement().satisfies(c -> {
            assertThat(c.reason()).isEqualTo("the Commerce Department delaying the chip tariffs");
            assertThat(c.probability()).isEqualTo(0.6);
        });
    }

    @Test
    void theMeasuredReturnSetsTheDirectionButStaysOutOfBothPrompts() {
        when(jev.explainsMove(anyString(), any())).thenReturn(OptionalDouble.of(0.8));
        when(summarizer.reason(anyString(), anyString(), anyString())).thenReturn(Optional.of("delayed tariffs"));
        causes.judge("SPY", START, END, MEASURED, List.of(RALLY));

        String window = "rose between 2026-11-25T12:00:00-05:00 and 2026-11-25T14:00:00-05:00 (Eastern time)";
        verify(jev).explainsMove(eq(MoveCauses.judgeInput("SPY", window, MoveCauses.text(RALLY))), eq(Direction.UP));
        verify(summarizer).reason(eq("SPY"), eq(window), anyString());
        verify(jev, never()).explainsMove(contains("Measured return"), any());
    }

    @Test
    void missingCandlesLeaveTheReturnOutOfThePrompt() {
        when(jev.explainsMove(anyString(), any())).thenReturn(OptionalDouble.empty());
        causes.judge("SPY", START, END, null, List.of(RALLY));
        verify(jev).explainsMove(eq(MoveCauses.judgeInput("SPY",
                "moved between 2026-11-25T12:00:00-05:00 and 2026-11-25T14:00:00-05:00 (Eastern time)",
                MoveCauses.text(RALLY))), eq(Direction.UNKNOWN));
    }

    @Test
    void aPositiveScoreWithoutAnExtractedCauseAbstains() {
        when(jev.explainsMove(anyString(), any())).thenReturn(OptionalDouble.of(0.9));
        when(summarizer.reason(anyString(), anyString(), anyString())).thenReturn(Optional.empty());
        assertThat(causes.judge("SPY", START, END, MEASURED, List.of(RALLY))).isEmpty();
        assertThat(causes.judge("SPY", START, END, MEASURED, List.of(RALLY))).isEmpty();
        verify(jev).explainsMove(anyString(), any());
        verify(summarizer, org.mockito.Mockito.times(2)).reason(anyString(), anyString(), anyString());
    }

    @Test
    void verdictsAreCachedButFailuresAreRetried() {
        when(jev.explainsMove(anyString(), any())).thenReturn(OptionalDouble.empty());
        assertThat(causes.judge("SPY", START, END, MEASURED, List.of(RALLY))).isEmpty();
        assertThat(cache).isEmpty();

        when(jev.explainsMove(anyString(), any())).thenReturn(OptionalDouble.of(0.8));
        when(summarizer.reason(anyString(), anyString(), anyString())).thenReturn(Optional.of("delayed tariffs"));
        causes.judge("SPY", START, END, MEASURED, List.of(RALLY));
        causes.judge("SPY", START, END, MEASURED, List.of(RALLY));
        verify(jev, org.mockito.Mockito.times(2)).explainsMove(anyString(), any()); // the failure + one real call
        causes.judge("NVDA", START, END, MEASURED, List.of(RALLY));
        causes.judge("SPY", START.plusSeconds(60), END, MEASURED, List.of(RALLY));
        // The return isn't in the prompts, so a different return or candle time reuses the verdict...
        causes.judge("SPY", START, END,
                new MoveCauses.MeasuredReturn(MEASURED.start(), MEASURED.end(), new BigDecimal("2.5")), List.of(RALLY));
        causes.judge("SPY", START, END,
                new MoveCauses.MeasuredReturn(MEASURED.start(), END, MEASURED.percent()), List.of(RALLY));
        assertThat(cache).hasSize(3);
        // ...but the opposite direction is a different question.
        causes.judge("SPY", START, END,
                new MoveCauses.MeasuredReturn(MEASURED.start(), MEASURED.end(), new BigDecimal("-2.13")), List.of(RALLY));
        assertThat(cache).hasSize(4);
        assertThat(cache.keySet()).allMatch(key -> key.startsWith("eventalpha:move-cause:v5:"));
    }

    @Test
    void jevQuestionNamesTheDirectionAndSaysWhatCountsAsNo() {
        var q = JevClient.question(Direction.DOWN);
        assertThat(q.get("type")).isEqualTo("noul");
        assertThat((String) q.get("instructions")).contains("price decline").contains("not just the size of the move");
        assertThat(q.get("criteria")).asString().contains("only reports that prices moved");
    }

    @Test
    void moveWindowUsesEasternOffsetsAtBothEndpoints() {
        assertThat(MoveCauses.describeMove(START, END, Direction.UP, null))
                .isEqualTo("rose between 2026-11-25T12:00:00-05:00 and 2026-11-25T14:00:00-05:00 (Eastern time)");
        assertThat(MoveCauses.describeMove(Instant.parse("2026-07-20T16:00:00Z"),
                Instant.parse("2026-07-20T18:00:00Z"), Direction.DOWN, null))
                .isEqualTo("fell between 2026-07-20T12:00:00-04:00 and 2026-07-20T14:00:00-04:00 (Eastern time)");
    }

    @Test
    void simultaneousIdenticalJudgmentsShareOneJevCall() throws Exception {
        var release = new java.util.concurrent.CountDownLatch(1);
        when(jev.explainsMove(anyString(), any())).thenAnswer(invocation -> {
            release.await(5, java.util.concurrent.TimeUnit.SECONDS);
            return OptionalDouble.of(0.9);
        });
        when(summarizer.reason(anyString(), anyString(), anyString())).thenReturn(Optional.of("delayed tariffs"));
        try (var pool = java.util.concurrent.Executors.newFixedThreadPool(2)) {
            var first = pool.submit(() -> causes.judge("SPY", START, END, MEASURED, List.of(RALLY)));
            var second = pool.submit(() -> causes.judge("SPY", START, END, MEASURED, List.of(RALLY)));
            Thread.sleep(200); // both requests are waiting on the same in-flight judgment
            release.countDown();
            assertThat(first.get()).hasSize(1);
            assertThat(second.get()).hasSize(1);
        }
        verify(jev, org.mockito.Mockito.times(1)).explainsMove(anyString(), any());
    }

    @Test
    void aJevScoreIsKeptWhileReasonExtractionIsRetried() {
        when(jev.explainsMove(anyString(), any())).thenReturn(OptionalDouble.of(0.9));
        when(summarizer.reason(anyString(), anyString(), anyString()))
                .thenReturn(Optional.empty(), Optional.of("delayed tariffs"));

        assertThat(causes.judge("SPY", START, END, MEASURED, List.of(RALLY))).isEmpty(); // no grounded reason yet
        assertThat(causes.judge("SPY", START, END, MEASURED, List.of(RALLY))).singleElement()
                .satisfies(c -> assertThat(c.reason()).isEqualTo("delayed tariffs"));
        verify(jev, org.mockito.Mockito.times(1)).explainsMove(anyString(), any()); // scored once
        verify(summarizer, org.mockito.Mockito.times(2)).reason(anyString(), anyString(), anyString());
    }
}
