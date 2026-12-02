# December 2, 2026 — NBA ceiling and residual-dependence research

Research-only checkpoint. Do not modify live scoring, solver defaults, or deploy based on this experiment.

## Provenance and protocol

Existing archived public NBA SportsDataverse capture `NBA_SportsDataverse_20261201_Rolling_Capture.zip`, SHA256 `379e1df457a0bd7e07a5225bfb28d245750ae231db00f3137a776cc576da629c`. Verified player boxscore hashes against original manifest, reconstructed exact six prior played games per matched replay row, checked every prior date precedes target, reconciled target dates/minutes/FD scores. FD = PTS + 1.2 REB + 1.5 AST + 3 STL + 3 BLK - TO. Conditional-on-playing sample. Fit on 10,394 previous-season rows Nov 1 2025–Apr 12 2026, evaluate on 2,462 later rows Oct 31–Nov 29 2026, 28 dates. No target-season fitting in this calculation; these dates have been reused elsewhere, so not an untouched prospective holdout.

Mean = six-game average minutes times pooled FD/minute, equivalent to six-game average FD. Raw empirical p85 = linear 85th percentile of prior six FD results. Calibration alternatives: prior-season p85 of mean residual (actual minus mean), added to mean: pooled +10.633333; by forecast-minute bands <=16: +9.7125, >16–25: +10.666667, >25–34: +10.865, >34: +10.3925. Scaled alternative: residual divided by square root of equal variance blend of player's six-game sample SD and prior-season band median SD (6.552669, 8.031604, 8.802282, 9.605397), floor 1; prior-season standardized q85=1.249659. No additive correction to DAILY or external provider p85 is authorized.

## Results

| Method | Coverage | Equal-date quantile loss |
|---|---:|---:|
| Raw six-game p85 | 77.2949% | 2.765379 |
| Pooled residual calibration | 86.4338% | 2.570878 |
| Minute-band residual calibration | 86.3932% | 2.565460 |
| Shrunk individual-SD calibration | 86.1901% | 2.604563 |

Paired date-block bootstrap, 4,000 draws seed 137472: band-minus-raw loss -0.199919, interval [-0.296603,-0.093208]; pooled-minus-raw -0.194501, interval [-0.292119,-0.088367]. Both simple calibrations improve all four minute-band quantile losses; no demonstrated material incremental benefit of band vs pooled. <=16-minute band still overcovered: pooled 92.53%, band 90.46%. Prefer simple pooled shadow comparator, retain band and scaled challengers.

## Dependence diagnostic

Symmetric pooled residual correlations across all unordered player pairs in a date. Same team 6,847 pairs; opposing teams same game 7,257; different games 113,066. Total FD residual correlations +0.01572, -0.01027, -0.00180 respectively. Minutes component ((actual minutes - forecast minutes) times pooled prior rate) +0.08030, +0.08268, -0.00440. Rate component (actual FD - actual minutes times prior rate) +0.00866, -0.02972, -0.00007. Pairs overlap, no independent-pair significance claim or direct covariance promotion. Investigate coherent minutes allocation, rate shocks and block uncertainty separately. Avoid blanket game correlation.

## Acceptance and continuation

- Freeze exact live mean/availability/quantile forecasts prospectively, pair with verified outcomes, compare conditional and unconditional distributions separately. Evaluate p50/p85 loss and coverage by minute/role cohort, then portfolio simulation calibration. Do not sum marginal p85 as lineup p85.
- Expand candidate generation using prelock-defined credible upside, multiple salary structures and individual core exclusions at equal candidate/compute budgets. Deduplicate legal rosters; compare forecast cost and selection quality independently. No arbitrary caps or hindsight selection. Dec 1 archived retrospective test: best mean 315.777, forced Barnes 311.351, Ingram 312.759, Siakam 310.770. These are counterfactual feasibility tests, not demonstrated prospective edge.
- Personal selections stay separate from model roster decisions. Haliburton and Hachimura were personal-only on Dec 1. Latest outcome ledger 48 played, 7 DNP, 153 unresolved; do not impute missing outcomes. Continue official final boxscore recovery.
- Preserve RC1, NFL staging recovery and hosted database persistence. Last verified code checkpoint b002e2d4daa4ec7ec7956a6049ae8ba7f64e43c7: 1,348 passed, 12 subtests, all 12 workflows successful. No live code changes here.
- Fantasy Points Data, public newsletter and public articles count as one NFL source family; accessible free numerical research only, no weight promotion until validation. Preserve full NBA/NFL roadmap, MLB deferred. No additional Codex usage.

Reproducible analysis script, parameters, paired rows, bootstrap, minute-band metrics and pair moments saved in conversation artifact `Dec02_ceiling_validation.zip`, SHA256 `b27956b7555fed9fd09805e50b0bb6bb4ac545891ab49fd82de16b770c1c2805`. This document does not imply that the archive is uploaded to the repository.
