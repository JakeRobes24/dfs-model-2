# November 30 NBA season-scale recent role rate ablation

Predecessor a7939df04fe36ba90802c27c00621ace7e884676 passed all eight workflows. Executed local Python on the original verified SportsDataverse archive SHA256 f55b6febeefac3ca880d0dc88b06f2a9511dee849ee40eb6d411a1ec6b27ec89; ZIP and all four original source hashes validated. Exact game/team/player/date joins to six earlier played rows; target actuals not used to forecast. Six rows with no shot opportunities in the last two games were excluded on common support (three earlier, three later). Earlier season reference 4,513, subsequent earlier-season tuning 5,878, later season evaluation 2,459 across 28 dates. Identical projected minutes (75% six-game mean +25% recent-two mean), prior reference and fixed six-component shrinkage strengths for all variants. Both six and two game component forecasts use factorized shot opportunity and scoring conversion. Fit blend weight toward recent-two forecast on earlier season equal-date FD MAE, unconditional or separate for absolute recent-two versus older-four minutes change >=4. Grid 0,.25,.5,.75,1. Selected unconditional .25 and regime shift 0/steady .25. No role labels inferred from target outcomes.

| Equal-date FD MAE | Six game | Uniform | Regime |
|---|---:|---:|---:|
| Tune |8.20645|8.20135|8.19881|
| Evaluation all (2459)|7.91758|7.93394|7.92369|
| Shift >=4 absolute (975)|7.80478|7.83460|7.80478|
| Steady (1484)|8.00224|8.01280|8.01280|
| Increase >=4 (519)|7.79158|7.82816|7.79158|
| Decrease >=4 (456)|7.78006|7.78694|7.78006|

Regime-minus-six date bootstrap 95% [-.00745,.01965], 11/28 improved dates, 10,000 fixed-forecast date resamples, seed 20261130. Reused already inspected conditional-played sample, no adjustment for repeated-player or parameter uncertainty. No robust improvement from extra recent component weighting; reject automatic recency-based role rate adjustment, not genuine externally confirmed role changes. No live DAILY comparison or availability claim. Three focused local tests passed. Exact script, dependency, manifest and 2,459 paired rows archived in Library /DFS Model 2.0/Historical Research/NBA_Season_Role_Rate_Research_Nov30.zip (libfile_76fbbf04e0f081918c81f70029c0584f), SHA256 5e1f4c437643688ad4e8c18db10a48cc549cf42aac7a66bb24aa18aff6bf43e9. Reproduce with archived nba_role_rate.py ORIGINAL_ARCHIVE summary.json. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/949b50fcdbbc9fa1b43712a88c76424652f7b4cb/research-evidence/2026-11-30/nba-season-role-rate-research.json). Repository extracted core and three tests committed; CI pending. Preserve 55 sources, RC1, NBA/NFL priorities, no production or MLB changes.
