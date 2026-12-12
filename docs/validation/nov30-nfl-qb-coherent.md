# November 30 QB passing workload and coherent efficiency

Predecessor abf52f5368ec06303ffa4451fcb3c76f2e87758d passed all eight workflows. Local Python executed using archived weekly snap/pressure source, SHA256 7379974f9351dea63f60b35b755dc92064a402b7b7a0f60d031de5c73871783b. Existing loader verified all eight raw-file hashes. Exact schedule/game/team/player/component joins, four consecutive earlier completed same-team positive-snap observations, QB prior role >=65% offensive snaps and >=10 attempts each. All 426 matched QB observations reconcile attempts, completions and yards; no extra exclusions. Prior same-season QB peer rates exclude focal player.

Fit team workload on earlier 2025 through week 12 (160 rows), then tune completion and yardage rate shrinkage independently on earlier-season pooled count MAE. Use 121 later 2025 observations as a further chronological comparison and 145 2026 observations (91 games/7 weeks) as the frozen cross-season test. Workload fit selects zero extra recent-two share and .5 opponent volume. Completion pseudo-attempts 160, direct yardage pseudo-attempts 80, coherent yardage pseudo-completions 40. Compare personal four-game average, volume-only, pooled yards per attempt, and completion probability times yards per completion. Same predicted attempts for the three adjusted methods; no actual target opportunities used.

| Equal-week error | Personal | Volume only | Direct pooled | Coherent |
|---|---:|---:|---:|---:|
| Attempts |6.9488|6.2878|6.2878|6.2878|
| Completions |4.7555|4.4437|4.3846|4.3846|
| Passing yards |60.9136|58.0327|56.6594|56.8380|

Later 2025 yardage MAE 68.0572/63.4879/62.0793/62.1431 respectively. 2026 pooled yardage signed bias 4.8138/1.6052/.0065/.0731 yards. Direct pooled passing yards remains simpler and marginally more accurate than factorized completions. The original baseline is a historical comparator, not our deployed scoring or live reviewed DAILY projections. Retain direct and completion forecast methods for future prospective testing; no new live scoring weights or full-FD gain claim. Evaluation is conditional on played support, uses the previously examined 2026 weeks 5–11, and does not cover backups or availability prediction.

Five local tests passed, 580 paired test forecasts and exact code/dependencies archived in Library /DFS Model 2.0/Historical Research/NFL_QB_Coherent_Research_Nov30.zip (libfile_db15cccc8e48819180557db50d2da3e3), SHA256 5152b88a57ed4cf28ef4303c434574aaa6e6738ac79d67e92c4f8a6d3a9c4445. Reproduce by running archived nfl_qb_coherent.py with verified extracted weekly source directory. Repository extracted coherent formula and direct comparator, regression pending. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/e69316581382e0e9a0e46a3a7d356de2dd5875b8/research-evidence/2026-11-30/nfl-qb-coherent-research.json). Preserve RC1 and all 55 sources. No production or MLB change.
