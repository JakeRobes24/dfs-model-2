# November 30 role transfer and NFL receiving capture

## NBA production by minutes role

The new replay gives greater weight to the four preceding same-team games that were closer to the known pregame minutes forecast. It weights both each stat and its relevant opportunity denominator. The historical proxy is the previous four-game mean. November 29 uses the archived reviewed minutes. Observed target-game minutes, starters and absences do not enter the forecasts. This tests a minutes-role proxy in established roles. It cannot certify a new rotation following a lineup change.

The [private two-sport replay](https://github.com/JakeRobes24/dfs-model-2-history/actions/runs/46439556463) ran [the role model](https://github.com/JakeRobes24/dfs-model-2/commit/3090f989317e1af5f96f58695b0cb4e781c977b4) against the SHA-verified 4,841-observation official NBA archive and November 29 v14. The 1,397 training rows selected no extra role weighting. Training equal-date FD MAE was 7.875 for the existing six-component forecast versus 7.885, 7.899 and 7.927 at 12-, 8- and 4-minute bandwidths. The selected method tied the six-component forecast at 8.099 FD MAE on 902 held-out rows across eight dates. The best player-weighted holdout sensitivity was 8.084 after examining the holdout. The previous pooled-history forecast scored 8.065 on that same sample. On the 72 matched November 29 rows, reviewed forecasts scored 7.347 and the selected historical forecast scored 7.783. Keep the candidate code and reject automatic minutes-role weighting on this evidence.

Next predictive test: add independently observed starting and teammate-absence roles and subsequent timestamps to the archived pool, then compare performance in ordinary rotations, confirmed role transitions and in-game injuries separately. Verify rebound chances, potential assists and shot opportunities before proposing live weight changes.


## NBA original DAILY shot opportunities

Reconciled the original November 29 FanDuel and DAILY exports to the archived 3:30 p.m. component review. The source had verified minutes, FD projection and shot-attempt support on 98 of 99 rows. Forecast shot opportunities equal field-goal attempts plus 0.44 times free-throw attempts, scaled from original DAILY minutes to the same reviewed minutes used in every model. Hold the shooting conversion model and the other five production forecasts fixed. Compare the history-only opportunity estimate, a fixed 50/50 blend, and the DAILY shot rate outright.

| Method | Matched player-games | FD point MAE | FD point MAE excluding one in-game injury |
| --- | ---: | ---: | ---: |
| Archived reviewed forecast | 72 | 7.347 | 7.033 |
| History-only opportunity | 72 | 7.783 | 7.445 |
| Half DAILY shot rate | 72 | 7.865 | 7.541 |
| Full DAILY shot rate | 72 | 7.979 | 7.671 |

Both shot anchors worsened total FD error and neither improved the 20% blend into the archived reviewed forecast. Reject fixed DAILY shot anchoring for live use on this evidence. The executable replay accepts future verified export pairs. Retain the historical engine and prioritize independently timed role-aware shot, free throw and chance forecasts. The replay is one slate and five games, with no actual shot-count or independent expected-shot-quality evaluation. [Private replay](https://github.com/JakeRobes24/dfs-model-2-history/actions/runs/46442089896)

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

The [November 29 original-export dry run](https://github.com/JakeRobes24/dfs-model-2-history/actions/runs/46441332956) verified byte-for-byte FanDuel and DAILY inputs in the private recovery manifest and the frozen policy from the earlier results archive. The main receipt accounted for all 470 players and produced 73 receiving forecasts. The single-game receipt covered all 50 players, with 45 unique weekly roster candidate identities and eight receiving forecasts after the established history, status and DAILY gates. Of the 42 abstentions, 12 were unsupported positions, one was contest OUT, three lacked verified identity, 13 lacked verified DAILY targets and 13 lacked sufficient player history. The first dry run produced zero single-game forecasts with an empty crosswalk; the roster release supplied identity evidence for the follow-up. The roster snapshot was recovered after the game and is used only for replay identity. Simulated capture times test kickoff handling. The results leave the original lock certification, identity evidence freshness and prospective field calibration open.

The prior-season weights were fixed before this dry run. Neither receipt supplies official game-day clearance or a tested full-slate improvement. Review the 73 and eight forecasts next to the live policy and archive outcomes separately. [Private test receipt and fingerprints](https://github.com/JakeRobes24/dfs-model-2-history/blob/main/research-evidence/2026-11-30/role-workload-rc1-validation.json)

## Private archive verification

The private replay runner verified the actual published SQLite snapshot at the archive pointer, matching its manifest and readability. It contained 738 player and snapshot-player records, 633 actuals and four snapshots. This is a real private archive read. Owner-authenticated hosted save, backup publication after a new submission, and fresh hosted recovery remain release gates.
