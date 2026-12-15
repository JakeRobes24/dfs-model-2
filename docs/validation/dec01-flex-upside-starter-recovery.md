# December 1 FLEX upside and starter recovery

Continue the verified `cd67091bbf9279c5d0ad2e76254eeb1d785ea71a` draft. Existing live scoring, source weights, salary settings and solver defaults stay in place.

## Operational draft changes

- NBA saves each team's latest fully matched pre-tip starter evidence in a separate recovery artifact. Later partial or disputed checks and game locks stay visible in current coverage. They do not destroy the earlier evidence. The archive survives eligibility recomputation, portable checkpoint packing and a new session after tip. It is a provider observation and still requires operator and official-source verification for release.
- NFL single-game full-pool preview accepts up to eight exact FLEX challengers from a picker on the reviewed pool screen or the evidence bundle. The solver reoptimizes the MVP and every other FLEX under the same inputs, then reports the mean-point gap, salary, and roster changes. It reports a numeric break-even only when the baseline and the forced solve are both optimal. Unknown, excluded and unproven candidates carry explicit status. The comparison stays optional and does not change the baseline order. A positive gap is the extra individual FLEX output needed to tie the **frozen** baseline, with every other player's score held fixed. It does not estimate ownership, lineup winning probability or actual performance.
- The SportsDataverse research job now selects an explicit replacement input profile for the November 30 20:10 UTC upstream player-box asset, after checking the public release metadata separately. The original profile and all four original fingerprints remain in the reproducible code. Both profiles verify their own exact bytes and keep the same historical cutoff. Neither profile silently falls back to another. [Upstream metadata receipt](https://github.com/JakeRobes24/dfs-model-2-history/blob/cb9f563a64d1a9cc394a51a1cbeacd502d83c74f/research-evidence/2026-12-01/availability-and-predictive-replays/sportsdataverse-release-rotation.json)

## November 30 MNF whole-lineup challenge

Use the original 51-row contest and archived 22 selectable forecasts with the original exact slot salaries. The independent exhaustive replay verifies all 434,950 legal assignments and the forced optima. Actual outcomes do not enter the solver. The broader research report covers eight archived players at $4,000 or below and one higher-salary receiver. The cutoff and pricing do not establish a final active-pool receipt.

| Required FLEX | Best mean FD | Cost vs. 83.895 | Roster salary |
| --- | ---: | ---: | ---: |
| Tommy Tremble | 83.895 | 0.000 | $59,600 |
| Cade Otton | 82.435 | 1.460 | $58,400 |
| Mitchell Evans | 82.155 | 1.740 | $59,400 |
| Ted Hurst III | 81.955 | 1.940 | $59,800 |
| Jalen Coker | 81.080 | 2.815 | $60,000 |

Evans had an archived 3.185 projection and needed 4.925 points to tie the baseline under the fixed-other-player test. Four earlier scheduled games gave 2.5 targets, 42.75% offensive snaps, and 4.775 receiving FanDuel points per game. The break-even was reached in one of those four and twice in the ten earlier reconciled games. The previous Tampa Bay matchup yielded 4.9 receiving FanDuel points. The supplied final scored him at 9.4. These histories make Evans a plausible player to challenge and do not establish repeatable upside or a superior pregame mean forecast. The supplied leading lineup had the archived 76.09 mean and 170.96 actual. Its 7.805 mean gap to the unconstrained optimum says more about the full roster than the tight end substitution alone. The original two official inactives, official roster notes, source-coverage limits, and uncertainty about duplicate ranks remain preserved.

## Prospective research candidate for low-volume tight ends

Define the historically matched cohort as tight ends with positive offensive snaps in the target result and in the previous four scheduled team-game box records, averaging no more than three prior targets. The outcomes are at least four targets or at least six receiving FanDuel points. Use earlier weeks through 12 to set a flat reference, earlier weeks 13–18 to select four-game event-frequency shrinkage, and the next season for holdout. No salary, participation forecast, ownership, routes or touchdown market assumptions enter the score.

| Held-out season | Matched player-games | Four-target Brier, flat to shrunk | Six-FD Brier, flat to shrunk |
| --- | ---: | ---: | ---: |
| 2024 | 173 across 14 weeks | .21666 → .21192 | .14864 → .14334 |
| 2026 | 92 across 7 weeks | .15858 → .15686 | .13855 → .13574 |

Observed counts for the two events were 49 and 32 in 2024, and 17 and 15 in 2026. This is a new endpoint on previously used source archives. Preserve the modest gains for a prospective shadow comparison with market lines, routes, and practical full-slate alternatives. Keep existing slate selection weights. Reproduce with `python nfl_te_upside_replay.py --older <2023-24> --recent <2025-26> --output <summary.json>`. The private transfer contains exact replay hashes and the one-contest forced-FLEX runner.

[RC1 execution map](../RC1_EXECUTION_MAP.md) · [Private replay checkpoint](https://github.com/JakeRobes24/dfs-model-2-history/blob/main/project-control/2026-12-01-flex-upside-and-starter-recovery.md)
