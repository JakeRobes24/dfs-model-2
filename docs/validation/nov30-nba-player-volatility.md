# November 30 player-specific NBA volatility research and actual-score repair

Executed Python on the exact archived November 18 member (SHA256 8ec493160d935b4b4faed6efb144077f8c52fb5e2529d0b9023de1846a474e12). Six earlier complete observed appearances, same player/team, 5–60 minutes. 224 training observations November 7–11 and 240 held-out observations November 12–17. Excluded 43 incomplete/duplicate windows. No independent verification of continuous schedule coverage, starting status or injury chronology. Reused previously studied dates, not fresh prospective evidence.

Compare training-only empirical P10/P90 signed residuals with scaled residuals, using each player's earlier six-game population standard deviation and fixed scale floors (3 minutes, .15 FD/min, 5 FD points). No target outcome in forecast or scale. Nominal 80% intervals; lower minutes clipped at zero, no clipping of FD or rate. Report proper interval score (lower better) and coverage.

| Metric | Pooled interval score | Player-scaled score | Pooled coverage | Scaled coverage |
|---|---:|---:|---:|---:|
| Minutes |23.2845|22.9712|72.50%|75.42%|
| FD/min |1.2188|1.3076|78.33%|72.92%|
| FD points |40.4754|40.8261|72.08%|73.33%|

Minutes equal-date score 22.5587→22.2128. Higher prior minutes-volatility subgroup (112 rows) coverage 66.07→79.46%; lower volatility (128) 78.13→71.88%. Neither general production uncertainty nor minutes calibration reaches robust universal improvement. Keep minutes variant research-only; reject blanket player-specific scaling of scoring/rate intervals. No claim of calibrated injury probability or live fantasy improvement.

The original 2,591 observed records contain 20 negative FD totals calculated from box components. Corrected the separate archived NBA frozen pool grader to accept finite negative played scores rather than reject them. DNP/missing rules and nonfinite rejection unchanged. Added regression coverage. This is a grading correctness repair, not a scoring policy change.

Three local tests passed for the research script. Complete executable code, paired results and tests archived in Library /DFS Model 2.0/Historical Research/NBA_Player_Volatility_Nov30.zip (libfile_4337a10852b08191ac9b466be9a98abd, SHA256 04a61b08a8d43ccbcf7a8c0a6b188b57274cf24b99f759db65bd1a6a0b002c44); code resides in the research archive, not a production module. [Private evidence summary](https://github.com/JakeRobes24/dfs-model-2-history/blob/140f6f07f952f9952e7fafa0888d02cd8b2fd515/research-evidence/2026-11-30/nba-player-volatility-summary.json). Latest repository CI pending. No deployment or MLB work.
