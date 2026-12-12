# November 30 NFL red-zone target budget

Predecessor da151b98825ce271c776c7f70c669d10597b4ecc passed all eight workflows. Executed Python on the archived weekly snap/pressure and play opportunity ZIPs. Existing loaders checked eight weekly-source and seven play-source hashes (some sources overlap) and exact scoped schedule mappings. Use all-position weekly positive target counts, reconcile every count to archived play-opportunity summaries and team totals. 785 complete team-game target records, 85 excluded incomplete; 1,476 candidate rows excluded for missing prior team red-zone coverage. Rushing coverage insufficient for this comparison; no imputation.

Four consecutive prior completed team games for both clubs, with positive observed player snaps and at least four prior targets. Prior player red-zone target count held identical. Compare existing workload forecast times player red-zone rate with own historical share of team red-zone targets multiplied by 75% own prior team red-zone target average + 25% opponent prior allowed red-zone target average. Existing overall target-volume weights retained. Fit blend 0,.25,.5,.75,1 on earlier season equal-week target-count MAE. No target actual count used in prediction. 2025 train 984 rows across 163 games/14 weeks, selects weight 1; equal-week MAE .665336→.658806. 2026 weeks 5–11 held-out 539 rows across 77 games.

| Equal-week red-zone target MAE | Control | Team budget |
|---|---:|---:|
| Overall | .646512 | .643611 |
| RB (137) | .431589 | .425709 |
| WR (265) | .731752 | .728073 |
| TE (137) | .701054 | .701721 |

Five of seven evaluation weeks improve. Pooled MAE .646886→.643875. Overall equal-week gain only .45%; TE worsens slightly. No claim of improved touchdown probabilities, fantasy scores, player availability, or live lineup quality. Same previously examined conditional-played historical period, incomplete support; keep comparator only, no automatic weight change.

Exact executed Python, three local tests, 1,523 matched forecasts and manifest archived in Library /DFS Model 2.0/Historical Research/NFL_Redzone_Budget_Research_Nov30.zip (libfile_1f55517007808191ae7a5487252eede6), SHA256 0e8c18dd0d0019e02059fbb8d1086d97ea0114b620c081136e74ae928ce77f76. Reproduce via archived nfl_redzone_budget.py extracted-weekly-directory original-play.zip --output summary.json. Repository extracted core includes additional finite-input guard and four tests; CI pending. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/39f9abdd878c7f4b21feab2066619e9ff52c6e04/research-evidence/2026-11-30/nfl-redzone-budget-research.json). No production change or MLB; retain all RC1 priorities and 55 sources.
