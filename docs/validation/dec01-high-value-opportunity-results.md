# December 1 verified high-value NFL opportunity comparison

Verified historical research run: https://github.com/JakeRobes24/dfs-model-2/actions/runs/46601488345 (commit 14d00a975b90939c53c39f1b0ebc2ee10ee1d7af). Captured artifact: https://github.com/JakeRobes24/dfs-model-2/actions/runs/46601488345/artifacts/15464310918 (14-day retention). Train 2025; evaluate 2026 weeks 5–11. The forecast compares prior four-game count average with positional rate shrinkage; fitting minimizes equal-week MSE.

| Channel | Holdout rows | MAE baseline | MAE candidate | Equal-week MSE baseline | Equal-week MSE candidate |
|---|---:|---:|---:|---:|---:|
| Red-zone carries | 270 | 1.505556 | 1.459351 | 4.034982 | 3.703759 |
| Inside-five carries | 270 | .778704 | .757973 | 1.300075 | 1.137124 |
| Red-zone targets | 788 | .726840 | .695460 | .901127 | .771317 |
| Inside-five targets | 788 | .219226 | .225169 | .164079 | .137909 |

The rushing evaluation contains 259 RB and 11 QB observations; receiving contains 154 RB, 405 WR and 229 TE. All three receiving positions improve in red-zone target MAE, but all three worsen in inside-five target MAE. Training uses 645 carry and 1620 target observations. Original cohort excludes 6621 missing consecutive positive-history observations and 10 insufficient position-support observations. No prospective claim: the test conditions on observed positive opportunities and the previously explored season. Retain original scoring. Separate expanded explicit-zero cohort tests a broader support assumption; no touchdown or fantasy-score improvement has been established.
