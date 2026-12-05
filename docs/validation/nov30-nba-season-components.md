# November 30 NBA season-scale component production replay

Predecessor 56c2dbb2531e4c1bb2bf28e33aebae2a2418403e passed all eight workflows. Independently reopened original season acquisition ZIP; all four raw-source hashes and ZIP integrity passed. Exact game, player and team IDs, dates, six earlier verified consecutive scheduled games, played >=5 minutes, matched total fantasy points. All 10,394 earlier-season and 2,462 later-season rows retain complete component support. No new official NBA identity merge.

Use fixed previously selected 75% six-game and 25% recent-two minutes for every policy. Earlier season split: 4,515 matched outcomes before Jan 1 2026 for fixed position reference (last prior position G/F/C; pooled fallback), 5,879 later outcomes for component-specific shrinkage tuning, later season 2,462 outcomes across 28 dates for evaluation. All forecasts conditional on observed played support, no target opportunity/role/minutes in forecasts. Direct six-channel pooling uses pseudo-minutes of 30,60,30,240,30,120 in points/rebounds/assists/steals/blocks/turnovers order. Separate points model uses shot proxy FGA+.44 FTA with 30 pseudo-minutes for opportunity rate, 120 pseudo-opportunities for scoring conversion. Tune each channel on earlier-season equal-date MAE; no evaluation tuning.

| Equal-date MAE | Personal rates | Direct shrinkage | Factorized points |
|---|---:|---:|---:|
| Points |4.9302|4.8904|4.8251|
| Rebounds |2.0047|1.9668|1.9668|
| Assists |1.4857|1.4709|1.4709|
| Steals |.7834|.7641|.7641|
| Blocks |.5373|.5395|.5395|
| Turnovers |1.0173|.9945|.9945|
| Shot proxy |2.9810|2.9810|2.9920|
| FD |8.0472|7.9671|7.9122|

Factorized FD improves 21/28 dates vs personal rates; equal-date delta -.1350, fixed-prediction date bootstrap 10,000 replicates seed 20261130 interval [-.2096,-.0576]. Does not account for repeat players or fitted parameter uncertainty. Under-25 projected-minute group 1,128 rows FD 7.1570 to 7.0196; 25+ 1,334 rows 8.7888 to 8.6484. Opportunity and block errors worsen slightly; do not assert universal improvement. Same current-season holdout used for preceding role and minutes studies, not new prospective evidence. No comparison to live reviewed or DAILY. Keep challenger for forward comparison only.

Exact executed Python script, three locally passing tests, 2,462 matched predictions, summary and bootstrap preserved in Library /DFS Model 2.0/Historical Research/NBA_Season_Component_Research_Nov30.zip (libfile_7272eb9f85608191a82687238add98a8, SHA256 73792f541ce8b9b4785bd6730482fa2494759576ee58b27b52148e54ee8642d4). Script SHA256 baccf43196bea3ccb5da23a85d7e6b5e42d1f217ba4a8bc0ec1acdb4f1d65441. Reproduce using archived nba_season_components.py ORIGINAL.zip --output summary.json. Repository reusable core adds numeric guards and four synthetic tests; this extracted core is awaiting CI, not claimed identical byte-for-byte to the archive runner. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/9159ddb711bd78a780fd68fc806851356cd11c25/research-evidence/2026-11-30/nba-season-component-research.json). No production scoring or MLB work.
