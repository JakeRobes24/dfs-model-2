# November 30 NBA season-scale retrospective absence budget

Predecessor 626bb936b6823664422b026c39e9c6fc0fe911df: all eight workflows passed. Original season archive SHA256 f55b6febeefac3ca880d0dc88b06f2a9511dee849ee40eb6d411a1ec6b27ec89, ZIP integrity and all four original source member hashes checked during actual local Python replay. Use verified six-game consecutive team windows. Prior players must have an explicit record in every box; explicit DNP can contribute zero minutes, missing never becomes zero. Fixed blended baseline 75% six-game minutes and 25% recent-two minutes.

Identify a retrospective major absence using explicit target DNP, previous two-game average >=20 minutes and baseline >=15. This is postgame evidence, not independently verified injury or pre-lock availability. Distribute vacated baseline minutes only to prior-supported players with baseline >=5 who are not explicitly DNP, even if target participation is unknown; proportional to prior baseline, or double weight for a matching broad position. Allocation uses capped headroom and leaves residual; no forced normalization to 240 or implied coverage of every roster player. Fit fraction from 0,.25,.5,.75,1 on earlier-season equal-date minutes MAE. Both fit .25. Evaluation conditional on matched players who played with six prior positive-minute observations.

923 training rows, 209 team events / 192 games / 99 dates. 139 later evaluation rows, 27 team events / 25 games / 16 dates. Mean vacated minutes 29.2841 train, 31.8889 evaluation. Evaluation mean .4815 previously supported IDs lack a target record; those are not treated as absent. All later cases have enough headroom for the full proportional scenario. Compare identical prior FD rates.

| Equal-date MAE | Control | Proportional | Position-weighted |
|---|---:|---:|---:|
| All minutes |5.0313|4.9729|5.0137|
| All FD |8.5710|8.5103|8.5411|
| Under 25 projected min (58) minutes |6.9469|6.4317|6.5194|
| Under 25 FD |9.6831|9.3172|9.3899|
| 25+ projected min (81) minutes |3.4774|3.7932|3.8496|
| 25+ FD |7.4842|7.5772|7.5701|

Overall modest gains; larger apparent gain in lower-minute subgroup, deterioration for established higher-minute players. Do not select a new subgroup weight from the inspected evaluation results. Target DNP is hindsight, sample is small and current-season dates reused. No live injury modifier, role-specific promotion or proof of actual slate improvement. Future independent timed availability, confirmed roles and full-pool comparisons needed.

Executed script, three locally passing tests, summary and paired rows archived in Library /DFS Model 2.0/Historical Research/NBA_Season_Absence_Research_Nov30.zip, libfile_32bd6954c2d48191a23161b36a76bb77, SHA256 f8d0f8da53ae6a1ae2337a59ccca1e77bf717044169877f1b97c5e02eb0d9dd4. Run archived nba_season_absence.py ORIGINAL.zip --output summary.json. Repository adds reusable allocation/evaluation core and tests (CI pending, extra cap validation). [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/1efc7ee0756a630c8622255d2f842057c602b881/research-evidence/2026-11-30/nba-season-absence-research.json). Preserve all 55 sources and RC1 work; no production deployment or MLB.
