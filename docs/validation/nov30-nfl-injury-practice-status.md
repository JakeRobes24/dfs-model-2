# November 30 NFL injury designation and practice workload

Executed Python on NFL_Injury_Roster_Raw_Nov29.zip, SHA256 1f134ad3622f528191ff345d02ab46c628075066c20232582858340e6b806678, verified all eight source CSV hashes. Both injury files lack date_modified: report and practice categories are retrospectively recovered, not authenticated pregame observations. No causal claim, no automatic injury adjustment. Exact unique GSIS/PFR crosswalk and team/opponent/game joins; 870 team snap boxes meet completeness heuristic (>=25 records, sum offensive snaps within 10% of 11 times max). Four prior completed same-team positive-snap games required. 600 insufficient prior games, 1,144 lack four prior positive matched snaps. Scope 2025 regular season and completed 2026 weeks 1–11.

| Recovered label | 2025 positive / zero / missing | 2026 positive / zero / missing |
|---|---|---|
| Questionable |91 / 0 / 34|45 / 0 / 16|
| Doubtful |0 / 0 / 13|0 / 0 / 3|
| Out |0 / 0 / 110|0 / 0 / 52|
| Unlabelled report |418 / 1 / 16|246 / 1 / 4|

Missing snap record is unknown. For 2026 Questionable support the observed positive fraction is 45/61, with logical bounds 73.77–100% if missing records are unconstrained; not a calibrated active or participation probability. Out/Doubtful missing rows do not establish zero. Unlabelled is not confirmed healthy.

Fit additive residual adjustment to prior four-game snap share on positive-snap Questionable 2025 records (91). Practice groups shrink to pooled bias with minimum 20 and 30 pseudo-rows. Only Limited supported separate fit (60 rows). Frozen test on 45 played 2026 records, 35 games: snap-share MAE .144459 → .137271 pooled → .135577 practice-specific. Limited subgroup 27 rows .118826 → .109375 → .106553. Modest improvement on conditional played support, small sample, no verified injury timestamp, no independent fresh holdout. Preserve research, not live weights, and collect timed designations, practice and official active lists. No availability inference or FD projection claim.

Exact executed replay, three passing local tests and matched evidence saved to Library /DFS Model 2.0/Historical Research/NFL_Injury_Practice_Status_Nov30.zip, libfile_db51dfbf9ee481918934e74a534700ce, SHA256 17030de6762637e5ea688d7c2f4aa593c04a2f8900f794d88565f2c7c9ec6713. [Private summary](https://github.com/JakeRobes24/dfs-model-2-history/blob/a931cbfc9e6cf00c6afcb8cb28581b94d527f789/research-evidence/2026-11-30/nfl-injury-practice-status-summary.json). Archive runner takes input ZIP and output JSON; repository adds guarded normalized-row reviewer and separate tests, pending CI. Previous NBA shot-budget batch all seven workflows passed. No production change or MLB. Preserve RC1, all prior research and slate timing.
