# November 30 role transfer and NFL receiving capture

## NBA production by minutes role

The new replay gives greater weight to the four preceding same-team games that were closer to the known pregame minutes forecast. It weights both each stat and its relevant opportunity denominator. The historical proxy is the previous four-game mean. November 29 uses the archived reviewed minutes. Observed target-game minutes, starters and absences do not enter the forecasts. This tests a minutes-role proxy in established roles. It cannot certify a new rotation following a lineup change.

The [private two-sport replay](https://github.com/JakeRobes24/dfs-model-2-history/actions/runs/46439556463) ran [the role model](https://github.com/JakeRobes24/dfs-model-2/commit/3090f989317e1af5f96f58695b0cb4e781c977b4) against the SHA-verified 4,841-observation official NBA archive and November 29 v14. The 1,397 training rows selected no extra role weighting. Training equal-date FD MAE was 7.875 for the existing six-component forecast versus 7.885, 7.899 and 7.927 at 12-, 8- and 4-minute bandwidths. The selected method tied the six-component forecast at 8.099 FD MAE on 902 held-out rows across eight dates. The best player-weighted holdout sensitivity was 8.084 after examining the holdout. The previous pooled-history forecast scored 8.065 on that same sample. On the 72 matched November 29 rows, reviewed forecasts scored 7.347 and the selected historical forecast scored 7.783. Keep the candidate code and reject automatic minutes-role weighting on this evidence.

Next predictive test: add independently observed starting and teammate-absence roles and subsequent timestamps to the archived pool, then compare performance in ordinary rotations, confirmed role transitions and in-game injuries separately. Verify rebound chances, potential assists and shot opportunities before proposing live weight changes.

## NFL role-conditioned carries and targets

The challenger transfers snap share only when both most recent games are on the same side of the older two-game mean and the difference between the two means is at least eight percentage points. The fit separates team opportunity and individual workload, freezes opponent weight, and fits recent opportunity share and snap-shift strength together by position and outcome. A position-only ablation isolates the extra snap information. Four immediate preceding team games, exact schedule and ID reconciliation, and target positive snaps define the retrospective support. The target snap share never enters the predictor.

| Held-out season | Metric | Player-games | Games | Four-game mean | Existing workload | Position only | Snap shift |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2024 | Carries | 2,189 | 208 | 1.3756 | 1.3684 | 1.3695 | 1.3712 |
| 2024 | Targets | 2,189 | 208 | 1.9234 | 1.9078 | 1.9079 | 1.9079 |
| 2026 weeks 5–11 | Carries | 1,073 | 99 | 1.3022 | 1.2517 | 1.2512 | 1.2567 |
| 2026 weeks 5–11 | Targets | 1,073 | 99 | 1.9119 | 1.8831 | 1.8786 | 1.8758 |

The earlier seasons contributed 2,254 (2023) and 2,252 (2025) training rows per workload. In the persistent-shift subset, incumbent versus challenger target MAE was 1.7863 versus 1.7934 on 908 records in 2024 and 1.8865 versus 1.8757 on 435 records in 2026. The 2025 fit chose a 0.25 modifier for WR/TE targets. The 2023 fit chose zero across positions. The candidate worsened RB carry errors in both tests. Reject the carry modifier and keep the small target effect experimental. For the next trial, use timestamped routes and actual starter/absence evidence to distinguish real role changes from changes in snap share, grade multiple future slates, and compare both workloads and complete scoring totals.

Public nflverse/PFR weekly data were matched and hashed in the private run. The schedule feed was refreshed since the earlier replay. There were zero unmatched seasonal player-stat rows after schedule reconciliation in either run, and the report preserves exact asset hashes. Snap share and receiving opportunity remain separate from route data and independent projection votes. The existing registry remains at 51 sources. [nflverse snap-count metadata](https://nflreadr.nflverse.com/reference/load_snap_counts.html)

## Forward NFL receiving shadow capture

The earlier direct touchdown calibration can now run before kickoff from the unchanged original FanDuel and DAILY exports. The capture reuses the exact contest parser, semantic DAILY matching and history rate code. It records the original input hashes, per-player crosswalk evidence, pregame capture time, schedule, clock cutoff and status across the full pool. It retains direct historical, touchdown-calibrated and coherent receiving forecasts with receiving-only FD subtotals and any-receiving-touchdown probabilities. Use a frozen prior-season fit, such as the 2026 result JSON from the [previous private replay](https://github.com/JakeRobes24/dfs-model-2-history/blob/10602751e687b9c82c142c160f709ef00bf581e6/research-evidence/2026-11-30/production-challenger-replays.zip). The archive's schedule snapshot must cover the entire contest. Identity evidence must be observed by capture time and use the CSV fields id, gsis_id, team, observed_at and source.

Run `python nfl_receiving_shadow_capture.py --archive HISTORY --contest CONTEST.csv --daily DAILY.csv --identities IDENTITIES.csv --policy FROZEN_POLICY.json --contest-id ID --season YEAR --week WEEK --captured-at ISO_WITH_OFFSET --output RECEIPT.json`. Use `--single-game` for the original MVP contest export. Archive with the original official status and lock receipts. Grade against complete verified post-slate data and compare with the same archived live policy on shared active players. Include multiple future main and single-game slates, the Brier score and receiving/full FD point errors before candidate adoption. The capture checks times against the archived schedule. A caller-supplied time is not an independent game-day certification.

## Private archive verification

The private replay runner verified the actual published SQLite snapshot at the archive pointer, matching its manifest and readability. It contained 738 player and snapshot-player records, 633 actuals and four snapshots. This is a real private archive read. Owner-authenticated hosted save, backup publication after a new submission, and fresh hosted recovery remain release gates.
