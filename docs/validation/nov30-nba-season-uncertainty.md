# November 30 NBA season-scale uncertainty calibration

Predecessor 1e4a117e6e8d2df1c7e708834de578fbab4e9d24 passed all eight workflows. Reopened verified acquisition archive SHA256 f55b6febeefac3ca880d0dc88b06f2a9511dee849ee40eb6d411a1ec6b27ec89. ZIP and four raw hashes checked in executed Python. Match exact prior six consecutive verified same-team player boxes; require all six positive minutes >=5, no target information used in forecasts, reconcile historical minutes and FD/min. Fixed 75% six-game and 25% recent-two minutes, six-game minutes-weighted FD rate.

10,394 earlier-season calibration observations and 2,462 later-season observations over 28 dates. Same previously inspected current-season evaluation, conditional on playing. Four policies: pooled residual P10/P90; forecast bands (<20,20–<30,30+ minutes; <20,20–<35,35+ FD); individual residual scale sqrt(prior six population SD squared + floor squared), floors 3 minutes/5 FD; and combined bands/scales. Minimum 100 calibration rows per band, otherwise pooled. Fit only earlier-season signed residuals. No target outcome used in constructing intervals. Equal-date averages.

| Metric | Pooled | Band | Individual scale | Band + individual |
|---|---:|---:|---:|---:|
| Minutes nominal 80% coverage |81.95%|82.55%|81.41%|81.19%|
| Minutes interval score |19.8763|19.4944|20.4036|20.1384|
| Minutes P90 pinball loss |1.0202|.9842|1.0630|1.0380|
| FD nominal 80% coverage |81.09%|80.07%|81.45%|80.79%|
| FD interval score |36.4875|35.5274|37.0960|36.8192|
| FD P90 pinball loss |1.99435|1.99437|2.06485|2.05627|

Lower proper scores are better. Forecast bands improve FD interval score 2.63% with slightly narrower ranges and near nominal coverage. FD upper-quantile loss is unchanged; no improved ceiling claim. Direct individual scaling worsens both interval scores. FD individual-scale low/high prior volatility pooled coverage 74.81/86.94%, versus pooled baseline 83.65/79.33%; individual scale overcorrects. Keep bands as research challenger and reject tested direct scaling. This is not a validated availability model, joint distribution, live projection, GPP or prospective improvement. Calibration parameters have no production integration.

Executed archive script and four local tests passed; exact runner, tests, 19,696 paired interval records, summary and manifest saved in Library /DFS Model 2.0/Historical Research/NBA_Season_Uncertainty_Research_Nov30.zip, libfile_b9224ce3c1388191a6de23e2d0c878d7, SHA256 a733488a683e131841aae2988e790a25296ab2927e011cc04515d50252dae15c. Reproduce using archived nba_season_uncertainty.py ORIGINAL.zip --output summary.json. Reusable core and five repository tests extracted with additional finite input checks; latest CI pending. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/4d52603dc8952ed39ba3ea1dc897c66297cca657/research-evidence/2026-11-30/nba-season-uncertainty-research.json). Preserve all RC1 requirements, 55 sources, NBA/NFL priorities; no production deployment or MLB.
