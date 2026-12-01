# December 1 expanded high-value opportunity evaluation

Verified run https://github.com/JakeRobes24/dfs-model-2/actions/runs/46601847855 on 1238a5b3887c5e030a3949f00df64a2a9f05ae87. Artifact https://github.com/JakeRobes24/dfs-model-2/actions/runs/46601847855/artifacts/15464800017 (14-day retention). Added 5,484 supported zero-channel records with another observed positive opportunity. Across both years, 534 evaluated player-channel observations have zero target-game volume (not necessarily receiving targets). Fit 2025, evaluate 2026 weeks 5–11. The grid selects 40 pseudo-opportunities in each category.

| Channel | Holdout rows | Baseline MAE | Shrunk MAE | Baseline equal-week MSE | Shrunk equal-week MSE |
|---|---:|---:|---:|---:|---:|
| Red-zone carries | 401 | 1.109102 | 1.079512 | 2.878949 | 2.636059 |
| Inside-five carries | 401 | .547382 | .535182 | .875289 | .768986 |
| Red-zone targets | 922 | .661063 | .638722 | .803999 | .687784 |
| Inside-five targets | 922 | .196855 | .200547 | .148841 | .124665 |

Three of four absolute errors improve; squared error improves all four. Still conditional on observed offensive opportunities, not an availability or complete-pool prediction. No prospective proof or scoring promotion. The initial coverage report incorrectly included 11/4 reconciled QB receiving rows in a denominator that excludes QB targets; corrected in the next code batch, no effect on benchmark pairs. Positive QB carry counts unmatched in original coverage were 245/584 in 2025 and 140/343 in 2026. A separate explicitly attributed kneel reconciliation diagnostic is being added; results pending, original benchmark unchanged.
