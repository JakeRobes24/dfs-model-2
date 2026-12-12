# November 30 shared NFL game covariance

Executed Python with all ten earlier research-member hashes and eight original raw source hashes verified. Reuse prior fit (2025 weeks <=12) and calibration (weeks 13–18, 1,153 players); 2026 weeks 5–11 evaluation (1,216 player-games, 99 games), same previously researched holdout. One full supported-player Gaussian residual matrix per game, identical marginals for independent/correlated comparators. 4,609 calibrated pair coefficients, 2,493 unsupported pairs set zero as an explicit modeling assumption. Uniform contraction of off-diagonals protects PSD without inventing unsupported edges; no contraction needed in these 99 games. Shared player draws, 8,000 per game, analytical group moments and weighted subset/MVP arithmetic supported. Mean absolute relative Monte Carlo SD discrepancy under 0.8% across groups. This checks internal simulation consistency, not true forecast accuracy.

| Group | N | CRPS independent → correlated | 80% coverage | Interval score |
|---|---:|---|---|---|
| All supported game players |99|15.071→14.948|75.8→85.9%|90.747→91.594|
| Four largest forecasts in game |99|11.147→11.041|60.6→64.6%|69.846→67.708|
| Four largest forecasts on team |191|9.538→9.461|70.7→72.8%|62.457→60.958|

CRPS lower better; game-cluster fixed-forecast bootstrap 95% difference intervals [-.2863,.0364], [-.1551,-.0542], [-.1270,-.0279]. Conditional on recorded positive snaps and support; repeated players, reused historical evaluation, and calibration parameter uncertainty are not accounted for. No claim of true field ownership, contest payout or full roster distribution. Larger groups have insufficient or excessive coverage, even when CRPS improves. Retain as research, collect future frozen full-pool forecasts and actuals.

Three focused Python tests passed locally for the exact covariance core. Full replay runner, inputs manifest, dependencies and paired rows in Library /DFS Model 2.0/Historical Research/NFL_Group_Covariance_Research_Nov30.zip (libfile_b6a064a785108191aa9d55640090fda2; SHA256 6ac8d334042f5129e024f6bac26acb8999b387f1a64ea920ec7b16fd86b27c71). See private summary research-evidence/2026-11-30/nfl-shared-game-covariance-summary.json. Core and tests added to development branch, not live optimizer.

Prior full regression 46457840598: one failed, 1,085 passed, 12 subtests passed; private fixtures unavailable. Hard-coded classic fixture count 16 disagreed with CI exhaustive reviewed-pool count 14. Remove unsupported hard-coded numeric reference and require optimal solver output equal exhaustive enumeration of actual reviewed input, retaining all legality and other assertions. Exact reviewed pool count discrepancy remains uninvestigated; latest CI pending. No live scoring or production deployment.
