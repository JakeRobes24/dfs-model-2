# November 30 NBA season-scale joint covariance

All eight predecessor workflows passed at 750e532220b30b1544cf0166023507b27d14e972. Actual local Python replay uses the verified SportsDataverse archive, SHA256 f55b6febeefac3ca880d0dc88b06f2a9511dee849ee40eb6d411a1ec6b27ec89, ZIP and all four raw source member hashes verified by the archived uncertainty loader. Six strictly earlier verified played games, fixed 75/25 six-game/recent-two minutes, six-game FD/min. Same previously inspected current-season played sample.

4,515 earlier-season rows before January 1 2026 calibrate Gaussian mean bias and SD in fixed FD forecast bands <20,20–<35,35+, minimum 100 rows. Remaining 5,879 earlier-season rows fit symmetric standardized residual pair correlations with each game weighted equally, minimum 30 games and shrinkage n/(n+50). Same-team 14,066 pairs/651 games, rho .05448; opponent 12,636 pairs/465 games, rho .00527. Frozen parameters applied to 2,462 later-season played observations across 208 games. Independent and joint forecasts use identical marginal means and scales. All matrices PSD without contraction. Group selection uses prior forecast among supported played players, not actual full contest rosters. Analytical Gaussian scoring, not new lineup simulations. Game-equal average, 2,000 fixed-forecast game bootstrap replicates seed 20261130; no repeat-player or fitted-parameter uncertainty accounted for.

| Group | N | Independent CRPS | Joint CRPS | 80% range coverage before/after | Interval score before/after |
|---|---:|---:|---:|---:|---:|
| All supported game players |208|20.1821|20.2408|78.37/83.65%|124.5233/125.3363|
| Top four per game |208|13.2266|13.2265|78.85/81.73%|83.0640/83.1364|
| Top four per team |381|13.1251|13.1016|75.72/78.61%|80.7357/80.1405|

All three CRPS delta bootstrap intervals include zero: all [-.1004,.2146], top4 game [-.0291,.0306], top4 team [-.0631,.0161]. Same-team coverage improves, but proper scores mixed. Whole supported group deteriorates. No blanket positive covariance adjustment, ceiling or GPP claim; retain research only. Conditional played support uses hindsight and same previously examined holdout, not pre-lock availability or prospective evidence.

Four local tests passed. Exact executed module, runner, loader, covariance dependency, tests, summary and 797 paired group records preserved in Library /DFS Model 2.0/Historical Research/NBA_Season_Joint_Research_Nov30.zip (libfile_6f5c87f329f88191bea307d277f19efb), SHA256 94b7c1cca895b5481e89edba747d39e97e8b6185f7a98093984abf41e6649a0b. Source script SHA256 c4f81cf414dd4f68596ab61147ddea909505b121066177450ee4edf6423cbd7b. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/d5bc2752450db6a695e31ea67960645266483f03/research-evidence/2026-11-30/nba-season-joint-research.json). New CI pending. No scoring/deployment or MLB change; preserve all 55 sources, RC1 and slate schedule.
