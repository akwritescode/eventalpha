package com.eventalpha.api.moves;

import com.eventalpha.api.moves.MoveRepository.Evidence;
import com.eventalpha.api.moves.MoveRepository.Explanation;
import com.eventalpha.api.moves.MoveRepository.ReturnComparison;
import java.time.Instant;
import java.util.Comparator;
import java.util.List;

/** The visible evidence and return period selected by the service. */
record MovePresentation(String source, List<Evidence> timeline, List<Evidence> calendar,
                        ReturnComparison comparison, WebMoveSearch.WebAnswer webAnswer,
                        boolean webFailed, boolean noCatalyst, String summary) {

    private static final Comparator<Evidence> NEWEST = Comparator.comparing(Evidence::publishedAt).reversed()
            .thenComparing(Evidence::id);

    static boolean earlierOfficial(Explanation result) {
        return result.catalystComparison() != null && result.catalystComparison().since().isBefore(result.start());
    }

    static MovePresentation resolve(Explanation result, WebMoveSearch.WebAnswer web, boolean failed, boolean replay) {
        boolean webCause = web != null && web.available() && web.answer() != null;
        boolean searchEmpty = web != null && web.available() && web.answer() == null;
        boolean mayLookBack = result.lookbackEligible() && (replay || searchEmpty);
        boolean official = result.foundInSources() && (!earlierOfficial(result) || (!webCause && mayLookBack));
        boolean external = !official && webCause;
        boolean calendar = !official && !external && mayLookBack && result.economicComparison() != null;
        boolean showEarlier = result.lookbackEligible() && ((mayLookBack && (!official || earlierOfficial(result)))
                || (external && web.publishedAt() != null && web.publishedAt().isBefore(result.start())));
        var comparison = official ? result.catalystComparison() : external ? web.comparison()
                : calendar ? result.economicComparison() : null;
        String source = official ? "official" : external ? "web" : calendar ? "calendar" : "window";
        Instant release = calendar ? comparison.since() : null;
        var timeline = result.timeline().stream()
                .filter(item -> !item.status().equals("economic_release"))
                .filter(item -> showEarlier || !item.timing().equals("before"))
                .filter(item -> official || !item.status().equals("explains_move"))
                .sorted(NEWEST).toList();
        var releases = result.timeline().stream().filter(item -> item.status().equals("economic_release")
                && item.publishedAt().equals(release)).sorted(NEWEST).toList();
        String summary = official ? result.summary() : comparison == null ? result.windowSummary() : "";
        return new MovePresentation(source, timeline, releases, comparison, external ? web : null,
                failed, source.equals("window") && !failed, summary);
    }
}
