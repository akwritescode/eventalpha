# Move explanation evals

The set in `move_explanations.json` includes a real NVDA catalyst, four Nov 25 SPY windows, and a
TSLA previous-close window on Thanksgiving. The positive case expects the [April 15 NVIDIA 8-K](https://www.sec.gov/Archives/edgar/data/1045810/000104581025000082/nvda-20250409.htm)
that disclosed H20 export restrictions and expected charges. The label uses the SEC document
URL so it works across warehouses with different database IDs. For a reproducible local replay,
`examples/move-window.sql` supplies the real filing with simulated observation times and X posts.
The linked 11 a.m.–2 p.m. and 8:30 a.m.–2 p.m. SPY cases ask different questions.

- **11 a.m.–2 p.m.** The warehouse result abstains. The web recaps are summarized as inputs
  for an article-level JEV eval. A recap that describes improving breadth or easing tech losses
  does not identify what triggered the bounce.
- **8:30 a.m.–2 p.m.** The timeline should retrieve the GDP and PCE releases. In manual
  review, check the morning dip and afternoon recovery independently. PCE can be a possible
  contributor to the dip when a source explicitly connects them. Dip buying after heavy selling
  is a hypothesis for the recovery. A reversal on a price chart does not establish who bought or why.

The noon–2 p.m. case has synthetic article controls for an exact-return recap, the same return for
a different window or ticker, the opposite direction, explicit attribution with a rounded return
and slightly different quote times, and explicit attribution without a percentage. The measured
returns for the two paired cases come from replay fixture candles, including the earlier opening
candle in the sparse 11 a.m. fixture. The synthetic articles do not represent market news.

## Repeatable API scoring

Run against an API with the case's market data and archived evidence.

```sh
python3 scripts/eval_move_explanations.py --base-url http://localhost:8081 --save-responses /tmp/move-baseline.json
python3 scripts/eval_move_explanations.py --responses /tmp/move-baseline.json
```

The report scores the three-article shortlist, catalyst decisions, citation targets, required context,
exchange-calendar closures, lookback eligibility, and evidence observed after the cutoff. It checks
that return comparisons use the cited event as their anchor, start on or before that anchor, and
end within the selected window. A fresh capture requires the resolved API presentation. The grader
checks its newest-first order, lookback eligibility, economic cutoff, calendar anchor, and
in-window behavior after a search failure. The economic cutoff keeps in-window releases and,
when lookback is eligible, allows up to 24 hours counted across open trading dates before the
window starts. If the lookback crosses an exchange holiday, record the warehouse's session
status in the case's `marketSessions` map, keyed by New York date with a boolean open flag.
Unlisted dates use the API's weekday default for missing session records. The TSLA case also
checks the XLY and SPY benchmark selection.
Candidate recall is computed for labeled IDs or URLs.
A missing required release is a coverage failure. Compare saved runs using the
same corpus, warehouse snapshot, and cutoff. The model-generated prose and the live web search
require manual review. The API grader checks whether citations are eligible and labeled,
while the reviewer checks whether they support the stated reason.

API integration fixtures cover an exact 1% boundary, a 0.1% net move with a larger intraminute
spike, a holiday next to an open session, and an article with a publication time between two
candle closes. The chat tests cover the precedence of web coverage over calendar context and the
replacement of the selected-window returns with the article or release comparison.
The backend presentation tests cover those source decisions directly, including replay behavior,
uncited lookback context, and the selected release group.

## Presentation scoring

`move_presentation.json` pairs synthetic API scenarios with the expected visible sections and exact
ticker, sector, and market returns. It covers small moves with and without in-window reporting,
web coverage taking precedence over calendar context, calendar fallback after an empty search,
pending searches, holidays, and cited articles with an unverified publication time. The eval
renders the production component and checks for extra return cards and conclusions. It runs as
part of the frontend test suite and requires no API keys.

```sh
cd web
CI=true npm test -- --watchAll=false --watchman=false --runInBand MovePresentation.eval
```

## Article-level cases

`article_judgments.json` adds 27 article judgments in five groups, on top of those in
`move_explanations.json` (34 in all). Real events (NVDA's Nov 23 reinstatement rally and Nov 24
giveback, SPY's Nov 25 morning selloff) are paraphrased in our own words with their `sources`;
measured returns come from warehouse candles. Everything else is marked `synthetic`, including a
fictional ticker (XQZR) so no claim is made about a real company. Each article has a `kind`:
real-paraphrase, buried-cause (the cause in the last paragraph of a long recap), multiple-causes,
attributed-by-analysts and explicit-cause should be accepted; recap-no-cause, hedged-speculation,
despite, wrong-date, wrong-ticker, wrong-direction, cause-after-window, no-move-described and
prompt-injection should not. A CI fixture check requires unique ids, a label on every article,
sources for every non-synthetic article, both labels in every group, and a valid
`expectedReasonPattern` on each positive fixture. The case-insensitive pattern describes the
expected cause using common paraphrases. When a fixture lists several causes, any supported
cause satisfies the pattern.

## Live article-level scoring

CI uses fixtures and mocks. To run the same JEV question and Claude extraction prompts with live
services, export `TYPESAFE_API_KEY` and `ANTHROPIC_API_KEY`, then run from `api/`.

```sh
EVENTALPHA_RUN_LIVE_MOVE_EVAL=1 ./gradlew test --rerun-tasks --tests '*LiveMoveModelEvalTest'
```

`EVENTALPHA_LIVE_EVAL_RUNS=3` repeats every JEV judgment (and Claude extraction) to expose
variance. The direction-only arm uses the current production prompts and checks whether each cause
should be shown and whether its text matches the expected cause. A pattern match checks the
expected attribution and can still miss extra claims in the reason.

The comparison arm uses the measured return, actual candle close times, and the JEV and Claude
instructions from commit `54019d0`. Both arms use the same configured model IDs. The JUnit XML
under `api/build/test-results/test/` records reasons for each run, false positives, hidden causes,
reason mismatches, JEV precision and recall, verdicts that flip, and scores near the threshold.
The direction-only arm determines the test result. The default suite uses no live model calls.

## Live cached-web reuse scoring

Export `ANTHROPIC_API_KEY` and run from `api/`.

```sh
EVENTALPHA_RUN_LIVE_MOVE_EVAL=1 ./gradlew test --rerun-tasks --tests '*LiveWebReuseEvalTest'
```

The single-excerpt cases require at least 75% recall with zero false positives or wrong reasons.
The mixed cases in `web_reuse_batches.json` check the exact citation and reason when a valid
source competes with wrong-date, undated, and post-close distractors. They include a window
that extends past the last trading candle. The mixed cases must all pass. Provider errors,
truncations, and invalid replies are reported separately and make the run fail. Only a completed
explicit `NONE` counts as a rejection. Set `EVENTALPHA_LIVE_EVAL_RUNS` to repeat each case.

## Live web-search probe

Export `ANTHROPIC_API_KEY` and run from `api/`.

```sh
EVENTALPHA_RUN_LIVE_WEB_EVAL=1 ./gradlew test --rerun-tasks --tests '*LiveMoveWebEvalTest'
```

The probe sends three historical windows through the production web-search controller with
fixture warehouse inputs. It reports uncached provider calls, cited answers, publication times
supported by citations, and answers that survive publication-range checks. The results are
diagnostic because search results vary. Undated in-window answers keep the selected-window
returns and summary.

The same opt-in suite includes a BE discovery regression for November 30, 2026. It sends the
observed price path through the production in-window search without supplying the counterparty.
The first live run found cited coverage of SpaceX's planned use of Bloom Energy fuel cells. A
later miss can reflect changes in search indexing, ranking, article access, or model output.
Treat this as a live retrieval diagnostic. Run `MoveDiscoveryQueryTest` to verify the submitted
query independently. Regular CI skips the live probe.
