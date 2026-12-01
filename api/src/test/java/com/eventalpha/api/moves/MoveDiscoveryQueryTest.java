package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;

import com.eventalpha.api.moves.MoveNarrative.Candle;
import com.eventalpha.api.moves.MoveRepository.PriceMove;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.junit.jupiter.api.Test;

class MoveDiscoveryQueryTest {

    @Test
    void identifiesALateRallyFromTheObservedSessionEvenAfterTheClose() {
        Instant start = Instant.parse("2026-11-30T20:41:00Z");
        Instant close = Instant.parse("2026-11-30T21:00:00Z");
        Instant end = Instant.parse("2026-11-30T21:11:00Z");
        var move = price("BE", "173.65", "193.55", "11.46", start, close);
        var path = MoveRepository.searchPath(move, start, List.of(
                candle("2026-11-30T20:41:00Z", "174"),
                candle("2026-11-30T20:54:00Z", "189.825"),
                candle("2026-11-30T20:59:00Z", "193.55")));
        assertThat(MoveController.discoveryQuery("Bloom Energy", "BE", start, end, Optional.of(path)))
                .isEqualTo("Bloom Energy BE Monday, Nov 30, 2026 late-session rally");
    }

    @Test
    void identifiesALateSessionSelloff() {
        // Flat until 3 PM ET, then down more than 1% into the close: the late leg is most of the move.
        Instant start = Instant.parse("2026-11-30T18:00:00Z");
        Instant close = Instant.parse("2026-11-30T21:00:00Z");
        var move = price("BE", "190", "186.5", "-1.84", start, close);
        var path = MoveRepository.searchPath(move, start, List.of(
                candle("2026-11-30T18:00:00Z", "190"),
                candle("2026-11-30T19:59:00Z", "189.8"),
                candle("2026-11-30T20:30:00Z", "188"),
                candle("2026-11-30T20:59:00Z", "186.5")));
        assertThat(path.hint()).isEqualTo("late-session selloff");
        assertThat(MoveController.discoveryQuery("Bloom Energy", "BE", start, close, Optional.of(path)))
                .isEqualTo("Bloom Energy BE Monday, Nov 30, 2026 late-session selloff");
    }

    @Test
    void identifiesAMorningSelloffAndRecoveryDespiteASmallNetReturn() {
        Instant start = Instant.parse("2026-11-30T14:30:00Z");
        Instant end = Instant.parse("2026-11-30T17:00:00Z");
        var move = price("NVDA", "100", "99.9", "-0.1", start, end);
        var path = MoveRepository.searchPath(move, start, List.of(
                candle("2026-11-30T14:30:00Z", "100"),
                candle("2026-11-30T15:30:00Z", "97"),
                candle("2026-11-30T16:59:00Z", "99.9")));
        assertThat(path.material()).isTrue();
        assertThat(MoveController.discoveryQuery("NVIDIA CORP", "NVDA", start, end, Optional.of(path)))
                .isEqualTo("NVIDIA CORP NVDA Monday, Nov 30, 2026 morning selloff and recovery");
    }

    @Test
    void usesCompanyTickerAndDatesWithoutInventingADirectionWhenPricesAreUnavailable() {
        assertThat(MoveController.discoveryQuery("Bloom Energy", "BE",
                Instant.parse("2026-11-30T20:41:00Z"), Instant.parse("2026-12-01T20:41:00Z"), Optional.empty()))
                .isEqualTo("Bloom Energy BE Monday, Nov 30, 2026 to Tuesday, Dec 1, 2026 stock news");
    }

    @Test
    void aMultiDayWindowUsesTheEpisodeDateWhenAClearHintExists() {
        var episode = new MoveRepository.SearchPath(true, "late-session rally", Instant.parse("2026-11-30T21:00:00Z"));
        assertThat(MoveController.discoveryQuery("Bloom Energy", "BE",
                Instant.parse("2026-11-27T15:00:00Z"), Instant.parse("2026-12-01T20:41:00Z"), Optional.of(episode)))
                .isEqualTo("Bloom Energy BE Monday, Nov 30, 2026 late-session rally");
    }

    private static PriceMove price(String ticker, String opening, String closing, String change, Instant start, Instant end) {
        return new PriceMove(ticker, new BigDecimal(opening), new BigDecimal(closing), new BigDecimal(change), start, end, end);
    }

    private static Candle candle(String started, String price) {
        return new Candle(Instant.parse(started), new BigDecimal(price));
    }
}
