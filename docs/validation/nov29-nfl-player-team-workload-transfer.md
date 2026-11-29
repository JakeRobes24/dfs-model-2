# Nov29 NFL player workload transfer — research only

Prior checkpoint c507955: NFL historical fixture (46234645975), NBA robustness (46234645993), full fixture-independent gate (46234645977) all report success; private-history integration not implied by the full gate. Existing team archive at private 01c5e8d68745ee02f20d18b87269e3f115ae4c2c, blob 1161ca01e02e84de338907820d2571a8379d60c8. Workload ZIP at same ref, blob f7faba3d3ea1691255c6432660022b8edc69de75. ZIP CRC32 and member lengths checked. New exact paired records and summary at private e66f79f69cdbedf8a46304cfb257b814852d8277, research-evidence/2026-11-29/nfl-player-team-workload-transfer.json, blob c8cdffae4665b61308a8323afae83f37689624bf; readback verified.

## Experiment
Match exact game/team/metric to existing chronological team forecast, require the player signal game to equal the latest matched prior team game, no target-week predictors. Multiply the archived player four-game average by 1 + strength * (team_blend/team_baseline - 1); team blend is the previously frozen .5 offense/.5 defense. Map rush plays to carries, pass plays to targets, total plays to snaps. These are proxy denominators, not measured player opportunity shares. Train strength on 2025 only over 0,.25,.5,.75,1; ties favor baseline. Reused historical evaluation in 2026, not pristine holdout. Each metric has 77/34 training/evaluation rows, 59/28 distinct games, 5 evaluation rows without team forecasts excluded. No missing observations converted to zero. 333 total metric rows.

| Metric | 2025 fitted strength | 2026 four-game MAE | 2026 adjusted MAE | 2026 last-game MAE |
|---|---:|---:|---:|---:|
| Carries | 1 | 2.161765 | 2.040414 | 2.617647 |
| Targets | 1 | 1.786765 | 1.661063 | 2.617647 |
| Offensive snaps | 1 | 6.470588 | 7.255261 | 14.411765 |

Targets improve in RB (15), WR (17) and TE (2) strata; TE support too small. RB carry MAE 4.8 -> 4.518836; WR 0.088235 -> 0.093620; TE both zero. Snaps worsen across all three positions. Do not promote any new scoring weight. This is an exploratory selected handoff sample, not full-roster player coverage, and four historical player game IDs and original publication chronology are unavailable. The fixed team strength was trained on related 2025 games, not independently validated by a prospective lock. Individual role/participation and source capture remain mandatory. No change to NBA or MLB, no deployment.

Run `python nfl_player_team_workload_transfer.py /path/to/nfl-team-matchup-transfer.json /path/to/nfl-sunday-validation.zip`. Exact archive math was executed in JavaScript; Python replay and latest CI are pending. Next: exact Python replay, broader full-roster workload histories, reconciled team targetable attempts and rushing attempts, injury-adjusted roles, production per opportunity and independent pregame source evidence. Keep prior scoring and candidate pipeline unchanged.
