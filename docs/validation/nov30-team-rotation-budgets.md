# November 30 team rotation and workload budgets

The executable team_rotation_replay.py builds comparable rotation forecasts from four earlier team observations. It weights whole-game shares and retains an explicit residual for opportunities without a supported assignment. The shadow forecaster leaves supplies associated with an explicit OUT input in that residual. It never treats a historical roster gap as confirmed news, and has no live optimizer integration.

## NBA

The historical archive contains 436 team boxes. Thirty-four boxes failed the regulation coverage test (overtime, duplicate or incomplete minutes). Another 196 lacked four usable earlier team observations. The replay uses previous observed games in this archive. They are not independently verified consecutive scheduled games. For a reconciled regulation box, a prior-window player absent from its scoring rotation has zero observed minutes. Target-box data are used for grading only. The fit uses 1,693 player-games before Nov. 18. It selected equal weight for the four-game and two-game estimates. This differs from the earlier fixed redistribution of the five highest projected players and from minutes-similarity weights for production rates.

| Minutes method | Holdout count | MAE |
| --- | ---: | ---: |
| Historical four-game team allocation | 1,177 | 5.957 |
| Last observed game | 1,177 | 5.953 |
| Selected two-/four-game mix | 1,177 | 5.780 |
| Selected with frozen reserve | 1,177 | 5.786 |

The mix improved five of eight dates across 85 holdout team-games. For the 232 players absent from the last observed box, minutes MAE declined from 6.459 to 5.959 versus four games. The earlier train sample had 2.980 other minutes per team. Reserving that amount in the holdout reduced residual RMSE from 7.126 to 6.584, increased residual MAE from 2.736 to 4.466, and barely changed player minutes MAE. The mixed result argues for keeping unresolved minutes visible without setting a universal reserve for live scoring.

On 44 matching Nov. 29 players, DAILY minutes MAE was 8.682, the archived 3:30 p.m. review 5.920 and the frozen history-based mix with reserve 6.467. Excluding one flagged in-game injury yields 8.707, 5.613 and 6.294 on 43. The historical rotation challenger improved on DAILY but did not beat the reviewed forecast. Forty-nine archived players lacked sufficient complete team history and six lacked a unique historical name/team match. The known final-lock receipt gap still applies.

## NFL

The comparator uses the existing team-volume estimate and its earlier-season-selected opponent weight. The challenger expands the pool to verified IDs observed in any of the four prior team games. It estimates players from average per-game share, where the incumbent uses pooled volume-weighted shares, and retains unassigned opportunities for quarterbacks, depth players and coverage gaps. The expanded player grading still requires a positive matched target-game snap record. It does not estimate participation or injury probability. Position or appearance changes in this sample are historical proxies, not pregame role news. Carries and recorded targets have separate team denominators and are not attempts, routes or complete play counts.

| Held-out season / count | Metric | Expanded pool, earlier weighting → re-fit | Regulars, exact incumbent → re-fit |
| --- | --- | ---: | ---: |
| 2024 / 3,621 expanded, 2,189 regulars | Carries | 1.2062 → 1.2022 | 1.3684 → 1.3743 |
| 2024 / same | Targets | 1.7758 → 1.7758 | 1.9078 → 1.9161 |
| 2026 / 1,714 expanded, 1,073 regulars | Carries | 1.1401 → 1.1312 | 1.2517 → 1.2318 |
| 2026 / same | Targets | 1.8093 → 1.8009 | 1.8831 → 1.8920 |

Carry recency selected 0.5 in both earlier training seasons. On the expanded subgroup lacking an incumbent regular forecast, carry MAE moved 0.9524 → 0.9391 (1,432) and 0.9739 → 0.9628 (641). Residual opportunity errors did not improve. Retain the conservation and coverage logic in shadow, with no change to the established regular player policy. Evaluate timestamped availability, routes and official active lists in fresh games, before testing individual reassignment and full-score impact.

## Reproduction and provenance

Run the module with --nba official_played_observations.json --nba-contest nba_component_replay.csv --nba-contest-day 2026-11-29 --nfl-old NFL_2023_2024 --nfl-recent NFL_2025_2026 --output team-rotation-replay.json. The input fingerprints and per-date/per-week MAE, RMSE and bias are in the preserved private results. Official NBA Rule 5 defines regulation and overtime, and the established nflverse feed provides PFR historical snaps. The 51-source registry is preserved.

- https://official.nba.com/rule-no-5-scoring-and-timing/
- https://nflreadr.nflverse.com/reference/load_snap_counts.html
