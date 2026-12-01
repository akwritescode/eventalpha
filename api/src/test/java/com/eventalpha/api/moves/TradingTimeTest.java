package com.eventalpha.api.moves;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.util.Map;
import org.junit.jupiter.api.Test;

class TradingTimeTest {

    private static final Duration DAY = Duration.ofHours(24);

    private static Instant floor(String start, Map<LocalDate, Boolean> sessions) {
        return MoveRepository.tradingTimeBefore(Instant.parse(start), DAY, sessions);
    }

    @Test
    void aWeekdayWindowReachesBackOneCalendarDay() {
        // Tuesday Nov 24, 2026, 12:00 ET -> Monday 12:00 ET.
        assertThat(floor("2026-11-24T17:00:00Z", Map.of())).isEqualTo(Instant.parse("2026-11-23T17:00:00Z"));
    }

    @Test
    void aMondayWindowSkipsTheWeekendAndReachesFriday() {
        // Monday Nov 30, 10:00 ET: 10 hours on Monday, none on Saturday or Sunday, 14 on Friday -> Friday 10:00 ET.
        assertThat(floor("2026-11-30T15:00:00Z", Map.of())).isEqualTo(Instant.parse("2026-11-27T15:00:00Z"));
    }

    @Test
    void aClosedWeekdayFromTheCalendarIsSkippedToo() {
        // Friday Nov 27, 10:00 ET with Thanksgiving (Thursday) closed -> Wednesday Nov 25, 10:00 ET.
        var sessions = Map.of(LocalDate.of(2026, 11, 26), false, LocalDate.of(2026, 11, 27), true);
        assertThat(floor("2026-11-27T15:00:00Z", sessions)).isEqualTo(Instant.parse("2026-11-25T15:00:00Z"));
    }

    @Test
    void aWindowStartingOnAWeekendCountsBackFromFridayMidnight() {
        // Saturday Nov 28, 12:00 ET: Saturday doesn't count, all of Friday does -> Friday 00:00 ET.
        assertThat(floor("2026-11-28T17:00:00Z", Map.of())).isEqualTo(Instant.parse("2026-11-27T05:00:00Z"));
    }
}
