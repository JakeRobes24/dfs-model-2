# November 30 NBA team shot-opportunity budget

Executed Python on 2,591 archived official-source observations, verified November 18 JSON member SHA256 8ec493160d935b4b4faed6efb144077f8c52fb5e2529d0b9023de1846a474e12. Require both sides of regulation-length team boxes (240 minutes within .05), distinct IDs, finite nonnegative shot counts. Of 230 team boxes, 21 invalid/nonregulation, five missing opposing box, 142 insufficient paired prior history. Four earlier observed complete games per club, not independently consecutive scheduled games. Shot opportunity proxy is FGA + .44 FTA, not possessions or true shot count. Freeze personal share of historical team opportunity; compare own prior volume against own/opponent prior allowed blend. Fit grid 0,.25,.5,.75,1 on equal-date team opportunity MAE before November 11. No target volume or actual minutes in predictor. Player evaluation conditional on target participation and support in all four prior team games; not a full eligible pool or injury-aware forecast.

26 training team observations across 13 games and five dates, 196 player observations. Selected opponent weight .75; training team equal-date MAE 6.6583 to 5.1205.

36 held-out team observations, 18 games, six dates, 242 matched player observations.

| Metric | Own team history | Opponent blend |
|---|---:|---:|
| Team opportunity MAE, pooled |4.6469|4.5482|
| Team opportunity MAE, equal date |4.7637|4.7944|
| Player opportunity MAE, pooled |3.0974|3.0570|
| Player opportunity MAE, equal date |3.2242|3.1548|

Mixed outcome, no blanket opponent multiplier. Preserve the opportunity budget comparator; do not select a different weight after examining holdout. Shot conversion and other FD components held outside this test; no claim of improved fantasy score. Reused historical dates, incomplete schedule, small team sample. Need independent timely full team rotation, role and opportunity forecasts for forward comparison.

Three local tests passed. Source script, tests and complete results in Library /DFS Model 2.0/Historical Research/NBA_Team_Shot_Budget_Nov30.zip, libfile_c1678769c0188191a27d602db1d0b428, SHA256 4d2d8931c606330ef3987e5ff1855292719eaa24fcf4450907afc7e1e9b25e0a. [Private summary](https://github.com/JakeRobes24/dfs-model-2-history/blob/31a5d3ddd80898177d8e87222c87a1db1889227d/research-evidence/2026-11-30/nba-team-shot-budget-summary.json). Run python nba_team_shot_budget.py ORIGINAL.zip --output results.json. Previous NFL marginal scale checkpoint passed all seven workflows. New CI pending. No live scoring, production or MLB change. Preserve RC1 and today's scheduled development cutoff.
