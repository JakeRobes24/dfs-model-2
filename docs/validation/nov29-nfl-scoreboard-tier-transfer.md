# Nov29 NFL scoreboard tier transfer and context UI

Previous 17558c2: NFL, NBA and full workflows passed (46232936414,46232936283,46232936265). NFL-only changes. No production merge, scoring or simulation promotion, NBA or MLB edits.

## Chronological evidence
Third-party nflverse-derived schedule snapshots from antonwilms/sleeper-dashboard-data, nflverse/schedule/2025.json blob 8b1e133dc677767d7fc760ecfc6d9953e05fb651 and 2026.json blob b7235fea99d069c8e00890bb2ec4fda57b50785e. Direct original nflverse full CSV unavailable; derivative provenance documented at https://github.com/antonwilms/sleeper-dashboard-data. Positive nflverse closing spread denotes home favorite, confirmed by https://github.com/nflverse/nflfastR/blob/master/NEWS.md. Exact 435 eligible game input rows archived privately at fc6e869a70a62786050596e3cd26d89096e38aa6, research-evidence/2026-11-29/nfl-scoreboard-tier-inputs.csv; detailed output at 9dffbadf6b388b33c1e2abdbd2d087d0a9cae1f9, nfl-scoreboard-tier-transfer.json. Calculations actually executed on source rows in JavaScript; CLI Python exact archive replay not yet executed.

2025 regular season 272 games / 544 team outcomes: closing team implied score MAE 7.2472, residual bias +0.5754, population SD 8.9880. Frozen empirical residual distribution added to 2026 closing implied scores, clipped at zero and rounded half-up, transformed by existing FD points-allowed tier table. Comparator transforms single rounded implied score. Evaluation 2026 weeks 1–11, 163 games / 326 teams:
| Scoreboard proxy | N | Point MAE | Distribution MAE | Point RMSE | Distribution RMSE |
|---|---:|---:|---:|---:|---:|
| All |326|1.7239|1.7399|2.4645|2.3658|
| Implied below 18 |37|2.4595|2.3830|3.1665|2.7769|
| Implied 18–23.99 |165|1.6364|1.6683|2.4445|2.3881|
| Implied 24+ |124|1.6210|1.6432|2.2415|2.1966|
2026 team score MAE 7.2546. Distribution reduces RMSE and signed bias (-.2761 to -.1622), not overall MAE. No fitted 2026 parameters. Two team outcomes within game dependent. Closing market timing may be after fantasy contest lock; scoreboard totals include non-offensive points and are NOT verified FanDuel D/ST points allowed. Do not treat this as full defense projection accuracy or source independence. Next acquire exact D/ST allowance and event scoring outcomes, compare pre-lock time-stamped forecasts, and test sacks/turnover/TD components on common support before promotion.

New CLI python nfl_scoreboard_tier_review.py /path/to/nfl-scoreboard-tier-inputs.csv; seven synthetic test cases. New NFL staging expander accepts exact-contest manual market and kickoff weather JSON packets, displays game coverage/rejections and allows receipt download. No automatic source acquisition or authentication; no live scoring. New regression suites pending; hosted roundtrip unverified.