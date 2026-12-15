# December 2 — simple component rate replay

Research-only comparator; no live code changes. Archived SportsDataverse original SHA256 379e1df457a0bd7e07a5225bfb28d245750ae231db00f3137a776cc576da629c; verified player box hashes, exact date/game/player joins, six strictly earlier played games and shooting/FD arithmetic. Previous-season reference 5,757 through Jan18; tune 4,637 Jan19–Apr12; evaluate 2,462 Oct31–Nov29 2026 across 28 dates. Fixed six-game mean minutes, conditional played. Reused evaluation dates; not prospective. All nine component-specific recency blend grid searches (0,.25,.5,.75,1 toward recent two) selected zero on previous-season tune. Factorized scoring estimates six-game attempts/minute by 2PA/3PA/FTA, shrinks conversion toward reference pooled rates .546997/.362318/.789786 with 120 pseudo-attempts (upper grid boundary; uncertain strength). Other components retain six-game pooled rates.

| Method | Equal-date FD MAE |
|---|---:|
| Pooled six | 8.061915 |
| Recent two | 8.611091 |
| Uniform .25 recent | 8.056266 |
| Tuned component blend | 8.061915 |
| Factorized shooting only | 7.962676 |

Factorized-minus-pooled paired date bootstrap 4000 draws seed 137472: -.099239, 95% [-.148571,-.052307], 21/28 dates improved, all four projected-minute bands improved. Points MAE 4.9280 -> 4.8166. Attempts, assists, rebounds, steals, blocks and turnovers unchanged vs pooled. Oracle actual minutes diagnostic FD MAE 6.491355 -> 6.416432; not achievable prelock. Modest 1.23% gain against simple historical benchmark. No validated improvement over DAILY or existing Nov30 forward component capture (different reference, parameters and minutes). Earlier role-rate replay also discouraged automatic recent weighting. Compare both factorized methods with identical frozen live inputs and prospectively verified outcomes; do not promote this new variant without evidence. Focus next on verified role changes, opportunity and workload prediction, plus outstanding ceiling/candidate breadth and NFL research. Preserve RC1, hosted persistence, NFL staging recovery, separate personal attribution and full-pool outcome recovery (153 unresolved in previous Dec1 ledger, not rechecked here), MLB deferred. Last passing code b002e2d; no Codex usage.

Exact script, parameters, tuning grid, 2,462 paired rows, diagnostics and bootstrap archived in conversation artifact Dec02_component_rate_validation.zip SHA256 54933af40b8a2f672dfa61c003487fb93cde93563113d7659d5bfd7dfc51264f (not uploaded to repository).
