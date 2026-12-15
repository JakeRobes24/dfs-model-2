# Nov29 NFL team opportunity and efficiency matchup transfer

Previous 69907bf: NFL, NBA and full regression succeeded (46233580471, 46233580482, 46233580486). NFL research only.

## Evidence and exact support
Third-party nflverse-derived archive antonwilms/sleeper-dashboard-data. Schedule/teamcontext 2025 blobs 8b1e133dc677767d7fc760ecfc6d9953e05fb651 / 181986d206e22d1792ab8b1bfb7d05010cba4a1e; 2026 b7235fea99d069c8e00890bb2ec4fda57b50785e / 471041e113d2fe8c9141ef31fa8e695d5a0bc25f. Exact matched 846 team-game inputs and results saved to private history commit 01c5e8d68745ee02f20d18b87269e3f115ae4c2c, research-evidence/2026-11-29/nfl-team-matchup-transfer.json, readback verified. 2025 all 272 regular season games; 2026 151 of 163 completed weeks 1–11 games, twelve missing in week 11; no conflicts among paired records. Match exact game, season, week, teams, opponents, count denominators, and offense to opposing defense values within .002 for rounded sums. These are the same underlying plays, not independent numerical providers. No authenticated historical publication timestamps.

Chronological comparison: four earlier matched team games for each offense and opposing defense. Prior defense obtained via prior opponent offense records, no target-week information. Pool EPA and success numerator/denominator, average counts. Train on 2025 only, row MAE grid {0,.25,.5,.75,1} opponent-history weight, ties favor lower weight. 416 training and 174 evaluation team-games per metric. All six select .5. Team rows within each game dependent; the reused historical period is not a pristine holdout. No fit on 2026. No automatic scoring changes.

| Metric | 2026 offense alone MAE | Frozen opponent blend MAE | Opponent alone MAE | Weeks 1–10 baseline / blend |
|---|---:|---:|---:|---:|
| Offensive plays |6.7529|6.0474|6.4569|6.7515 / 6.0124|
| Passing plays |7.3190|6.5546|6.9598|7.3692 / 6.5916|
| Rushing plays |5.9655|5.3578|5.5977|5.9201 / 5.3176|
| Passing EPA/play |.215511|.198944|.210662|.217373 / .199207|
| Rushing EPA/play |.141528|.136594|.150530|.141280 / .135993|
| Success rate |.061366|.057871|.066008|.060850 / .057218|

All six still improve on 172 team-games when incomplete week 11 is excluded. Pass/rush counts use source definitions, not individual targets or carries. EPA is expected points added, not fantasy points. No pressure, sack or offensive line individual ratings in the supplied team archive; those research priorities remain outstanding. Do not infer player volume or fantasy efficiency from team EPA alone. Preserve existing workload/role gates and exact contest restrictions. Next acquire missing week 11, add contemporaneous official schedule/role and team projection evidence; freeze an opponent-adjusted shadow before outcomes and evaluate independent prospective results. No new live model weights, NBA/MLB edits, or production deployment.

New Python CLI `python nfl_team_matchup_transfer.py /path/to/nfl-team-matchup-transfer.json`. Nine synthetic test cases cover season separation, coherent total/pass/rush volume, earlier-game windows, malformed inputs and missing paired games. JavaScript computations executed on exact archived inputs; Python exact archive execution not yet performed, CI pending.
