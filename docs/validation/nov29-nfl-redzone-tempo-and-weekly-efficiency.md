# Nov29 NFL red-zone, pace, and weekly rate research

Prior b385004: NBA 46235839754, NFL 46235839744, full fixture-independent 46235839803 passed. Exact private Python replay of earlier studies remains outstanding.

Reused exact 846 matched team rows from previous matchup study, source teamcontext 2025/2026 blobs 181986d206e22d1792ab8b1bfb7d05010cba4a1e / 471041e113d2fe8c9141ef31fa8e695d5a0bc25f; matched archive blob 1161ca01e02e84de338907820d2571a8379d60c8. Additional red-zone/tempo fields joined by exact team/game/opponent and play counts. Paired back history from existing docs/validation/nfl-yardage-evidence.json blob e154aeb2a85acc88489be72187503297fee8cb11. New private packet commit c93ba02011c732fd5b50ccc01ebc7d5773be8342, research-evidence/2026-11-29/nfl-redzone-tempo-and-weekly-efficiency.json blob f3a7a11056b756a3a6f6d88e294737ad5a56130d, readback verified.

Four prior matched team games; same opponent earlier opponents' offensive stats, pooled numerator/denominator for rates. Train blend weight on 2025 only, grid 0,.25,.5,.75,1. Evaluate unchanged 2026, with week 11 exclusion sensitivity. Red-zone pass rate, neutral pace and PROE opposing offense are game environment proxies, not attributed defensive effects. Conditional rates with zero denominator excluded. No causal, lineup or live scoring conclusions.

| Metric | 2026 n | Baseline MAE | Fitted MAE | 2025 fit |
|---|---:|---:|---:|---:|
| Red-zone trips |174|1.193966|1.112428|.25|
| Red-zone plays |174|4.018678|3.668822|.5|
| Red-zone TD/trip |171|.289242|.277884|.5|
| Red-zone pass rate |171|.161840|.154635|.5|
| Neutral seconds/play |173|2.430992|2.298770|.5|
| Pass rate |174|.092626|.081886|.5|
| PROE |174|.055036|.054880|.5|

PROE worsens on complete weeks 1-10 (.055394 -> .055505); do not claim stable improvement. All other metrics improve on complete weeks. Same historical season and dependent game rows as earlier research, not independent new evidence.

Weekly rate test on three archived backfield pairs: four previous matched rows, own pooled rate vs shrinkage toward same pair pooled rate; grid 0,5,10,20,40,80 pseudo-opportunities fit on 2025 only. Positive prior and outcome opportunity required. 2025 rushing/receiving 44/22 rows; 2026 14/12 rows, only two Rams players. Both select 80 (grid boundary, not evidence of optimality). Rushing rate MAE 1.155797 -> 1.320137 (worse), receiving 3.949050 -> 3.463453 (better). No generalization, participation prediction or automatic scoring. Exact compact rows saved, Python replay verifies summaries but does not rebuild raw back histories. JS executed; exact Python replay pending.

Pressure source retrieval: nflverse release metadata confirms advstats_week_pass_2025.csv (71483 bytes) and 2026 (40408 bytes) under pfr_advstats. Direct GitHub connector returned 404; local container cannot resolve github.com. No pressure values acquired. FootballStatLab and FTN remain candidate references; no numeric vote or independent-source claim. Next acquire actual weekly data, verify pressure definitions, blocking attribution and rushing/receiving per-opportunity forecasts on broad cohorts; preserve unchanged NBA and NFL live weights. No MLB or deployment.

CLI: python nfl_redzone_tempo_review.py /path/to/nfl-redzone-tempo-and-weekly-efficiency.json. Synthetic tests added; newest CI pending.
