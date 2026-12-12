# December 1 Next Gen Stats verified benchmark

Verified development commit: 2b093bd3b1fbb42d5c4f315aac49d915d3a8e7c6. All ten PR workflows completed successfully. [Acquisition run](https://github.com/JakeRobes24/dfs-model-2/actions/runs/46596251144) · [Captured artifact](https://github.com/JakeRobes24/dfs-model-2/actions/runs/46596251144/artifacts/15461243960). The artifact retention is 14 days; this receipt preserves numerical results and raw source fingerprints, not the entire raw archive.

| Metric | Matched observations | 2025 train n | 2026 holdout n | Train MAE baseline / candidate | Holdout MAE baseline / candidate |
| --- | ---: | ---: | ---: | --- | --- |
| Completions | 839 | 259 | 136 | 4.805985 / 4.711852 | 4.496324 / 4.427475 |
| Rushing yards | 850 | 156 | 66 | 31.807692 / 30.451558 | 29.583333 / 30.073621 |
| Receiving yards | 1876 | 203 | 97 | 31.357143 / 31.028745 | 33.693299 / 33.359983 |

The training-only fit selected 0.75 NGS historical rate blend for each component. This is a research comparison against a four-prior-game volume/rate baseline, not DAILY or a full fantasy-point forecast. Receiving holdout WR 75 rows 37.896667 / 37.311368; TE 22 rows 19.363636 / 19.889351. Rushing and TE transfer are not supported. Positive-volume tracking coverage and complete-four-game selection restrict the cohort; absence is not zero. Publication timing of individual historical observations is not authenticated.

Raw source SHA-256 recorded by the successful acquisition:
- ngs_passing.csv.gz: bd1092d42292e943c8e9803e101de362c7fef8b3e64e65a00cb71e6cee398891
- ngs_rushing.csv.gz: 35f11bbab56204dc7fd824b671be67a2073da36874f53329959f32581324ccf2
- ngs_receiving.csv.gz: c4abf76917c636691b6e4a7ee61113f7ce3778c5bffe22c2f8db49a3986da48e
- player_2025: f7b117394e1435efd368e31ed8a83fe14188c4f96d886b0e8930d986bb75bc1b
- player_2026: c4d84e324f0d43ca86737b7d9224ef8b2d25cbd3cf040b9d767c414901e80d38
- schedule: 2eb7a0c8eefce792fb51eb7ead6fe4868b2b847429219a6afba8e519ed550966

Next: report all positive-opportunity counting-stat denominators by position/season and separate actual-volume efficiency diagnostic from forecast-volume evaluation. Preserve the frozen historical fit, test on genuinely new pregame captures, compare with established reviewed projections and inspect availability/role effects. Do not promote scoring or treat the same NGS lineage as two sources. Original RC1 and cross-sport predictive roadmap unchanged.
