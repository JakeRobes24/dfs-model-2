# November 30 NFL passing and rushing event probability

Predecessor 3ebe4850ae4fd61599b15937b46c9552a9874b86: all eight workflows passed. Executed local Python replay on verified snap/pressure raw archive SHA256 7379974f9351dea63f60b35b755dc92064a402b7b7a0f60d031de5c73871783b; existing loader checks eight raw source hashes. Four consecutive completed earlier same-team positive-snap records; QB prior role >=65% offensive snaps and >=10 attempts each. No target actual opportunity used. Same conditional played and previously inspected 2026 weeks 5–11 support as preceding workload study.

Fit workload (team share/volume) and rate shrinkage independently on 2025 through week 12, with count MAE and any-event Brier objectives. Later 2025 weeks 13–18 fit additional negative-binomial dispersion for fixed means; compare Poisson probability 1-exp(-mu) with negative-binomial 1-(1+a*mu)^(-1/a). Evaluate frozen policies in 2026. Five comparators: personal four-game counts/rates, new workload only, workload plus count-MAE rate fit, workload plus event-Brier rate fit, event-fit with extra dispersion. QB train/calibration/test 160/121/145 each; RB 423/353/307. Workload weights QB (0,.5) and RB (.25,.5). Pseudo-opportunities selected QB 160 for both objectives, RB 80 count/160 event. Dispersion QB passing TD 0, QB interceptions .5, RB rushing TD .5.

| Event Brier (lower better) | Personal | Volume only | Count fit | Event fit | Extra dispersion |
|---|---:|---:|---:|---:|---:|
| QB passing TD |.16501|.16661|.15103|.15103|.15103|
| QB interception |.29989|.29710|.25881|.25881|.26627|
| RB rushing TD |.20694|.20583|.18729|.18682|.18934|

Count MAE personal to event-fit: QB TD 1.04828→.99620; QB interception .69828→.64762; RB TD .42020→.42486 (worse). Retain pooled-rate Poisson event challenger for independent prospective testing. Extra dispersion fit improves earlier calibration but worsens held-out QB interceptions and RB TD probabilities. Do not claim better full FD or ceiling accuracy, and do not promote event calibration into mean points. No target participation forecast, contest-pool comparison, red-zone evidence or fresh independent holdout. No production change.

Six local tests passed. Exact executed replay, loader, dependencies, 2,985 paired forecasts and manifest preserved in Library /DFS Model 2.0/Historical Research/NFL_TD_Probability_Research_Nov30.zip (libfile_b406719692708191b5347f2951977909); archive SHA256 7de6c62fb48a004fc5b7f3e9a3ebcd533ae2e8947d2bc127e264433a6c4fd805. Run archived run.py with extracted original raw directory. Repository probability core has additional input checks and calibration-fit test; CI pending. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/19da69f9ad81f0bc3079dd2af5cfce14f91c4a1e/research-evidence/2026-11-30/nfl-td-probability-research.json). Preserve 55-source registry, all RC1 work, NBA/NFL slate schedule. MLB deferred.
