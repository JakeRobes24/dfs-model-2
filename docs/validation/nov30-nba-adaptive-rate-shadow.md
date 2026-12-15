# November 30 NBA adaptive historical windows

Executed locally against the verified November 18 archive member (SHA256 8ec493160d935b4b4faed6efb144077f8c52fb5e2529d0b9023de1846a474e12). Eight prior observations had only 8 eligible training rows; chose six for support before comparing errors. 224 training rows November 7–11 and 240 held-out rows November 12–17, five dates each. 43 incomplete or duplicate windows excluded. Six prior observed same-player/team games, not independently consecutive; archive coverage incomplete. 5–60 minutes and complete FD stat fields. Conditional on observed participation, no target role or injury labels. Fit threshold and blend on earlier equal-date FD MAE. No new live projection settings.

| Policy | FD MAE | Minutes MAE | Equal-date FD MAE |
|---|---:|---:|---:|
| Six games |9.0063|4.7651|8.5968|
| Four games |9.4291|4.8169|9.0963|
| Two games |9.5181|4.8358|9.4129|
| Fixed 50% recent mix |8.9684|4.6620|8.7190|
| Adaptive minutes |8.8274|4.6429|8.5954|
| Adaptive rate |9.0230|4.7651|8.5994|
| Adaptive both |8.9823|4.6927|8.5584|

Minutes-only fit threshold 4 minutes and blend .5: 93 flagged holdout observations, FD MAE 8.6233→8.1616, minutes MAE 4.7789→4.4637; three of five dates improve overall, equal-date overall gain negligible. Rate-only fit threshold 12 and .75, joint threshold 12 and .5, only six flagged holdout observations each. Do not infer confirmed role or injury effects. Maintain longer pooled production rates, retain minutes-only shadow; prospective complete team/role data and matched live forecast comparison needed. No production, deployment or MLB change.

Four local focused tests passed. Full exact code/results archived in Library /DFS Model 2.0/Historical Research/NBA_Adaptive_Rate_Research_Nov30.zip, libfile_8b27dc79891c8191b9a2042670480826, SHA256 f20a786483d259e1c35750628da01d1f462836728110a22fb762f2102b8aa180. [Private summary](https://github.com/JakeRobes24/dfs-model-2-history/blob/fc06bf42287e002df843ea9ae2fc5e7b71c8f94b/research-evidence/2026-11-30/nba-adaptive-rate-shadow-summary.json). Run python nba_adaptive_rate_shadow.py /path/to/DFS_Model_2_NBA_Rotation_Replay.zip --output replay.json. GitHub regression pending.
