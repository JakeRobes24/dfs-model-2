# November 30 RB rushing workload-band efficiency

Predecessor 253131ad9dab91625c893bd4887eda8fd080855a passed all eight automated workflows. Actual local Python replay used archived weekly snap/pressure raw data, ZIP SHA256 7379974f9351dea63f60b35b755dc92064a402b7b7a0f60d031de5c73871783b; existing offensive-point/team-share loader validates raw-source hashes. Exact same-game/identity joins, four consecutive preceding same-team positive-snap games, prior carry count >=4. All policies use identical prior-only predicted carries from the existing .25 recent-share/.5 opponent-volume method.

Reference 241 RB observations in 2025 through week 9. Compare pooled yards per carry with fixed projected carry bands <5, 5–<12, 12+ (minimum 30 reference observations and 100 actual reference carries; otherwise pooled). Reference counts 61/79/101 rows and 201/706/1471 carries. Fixed earlier-season reference; 491 later 2025 observations tune pseudo-carry strengths on pooled yardage MAE. Both select 20. Frozen evaluation on 291 played 2026 observations across 97 games and seven weeks.

| Equal-week rushing yardage MAE | Personal rate | Pooled | Workload band |
|---|---:|---:|---:|
| Later 2025 tuning |24.0118|23.7711|23.7659|
| 2026 evaluation |24.6332|24.4055|24.4449|
| <5 predicted carries (59) |17.6083|17.4030|17.3131|
| 5–<12 predicted carries (100) |22.8091|22.8127|22.6870|
| 12+ predicted carries (132) |28.8506|28.5383|28.7248|

Pooled yardage error improves .92% versus personal rate using identical projected workload; workload bands do not improve aggregate yardage accuracy over pooled. Conditional per-carry error (positive actual/projected carries only) 1.6786/1.6261/1.6165, respectively. Keep simpler pooled comparator; do not choose subgroup weights on inspected evaluation results. Same previously examined 2026 weeks 5–11, conditional played sample, no live reviewed or DAILY comparison, no full-FD or availability claim.

Exact executed Python script, dependencies, three passing local tests, 873 paired test forecasts and summary archived in Library /DFS Model 2.0/Historical Research/NFL_Rushing_Workload_Band_Nov30.zip, libfile_8b6d11daac1c819182a518ef2487a944, SHA256 8f1538de8b814cc77dfe8ee05a099c66ff1efbdfb000a42c9a60bd5327a5c0b5. Run archived nfl_rush_band.py with verified extracted weekly source directory. Repository extracted formula and guards added, new CI pending. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/56930aa4fb109e8ee94668aea5598e77f04beb9d/research-evidence/2026-11-30/nfl-rushing-workload-band-research.json). Preserve RC1 and all 55 sources. No live scoring, production or MLB changes.
