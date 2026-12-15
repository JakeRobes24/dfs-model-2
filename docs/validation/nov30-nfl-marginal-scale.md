# November 30 NFL marginal uncertainty calibration

Executed Python with original eight raw source hashes verified by loader. Earlier 2025 weeks <=12 point fit; weeks 13–18 calibration (1,153 observations); 2026 weeks 5–11 evaluation (1,216 played observations, 99 games). Reuse earlier component forecasts. Position-median pregame forecast bands, population residual variance around pooled bias, minimum 30 rows per band and 30 pseudo-row shrinkage toward pooled variance. Means identical between comparators. Fit eleven pair relationships on calibration data only, removing prior evaluation-support selection; both comparators use identical game covariance structure. Missing correlations remain zero assumptions. Same previously inspected holdout; no new prospective evidence.

| Group | N | CRPS pooled → conditional | 80% coverage | Interval score |
|---|---:|---|---|---|
| Individual players |1216|3.4762→3.4187|82.57→83.80%|22.4422→21.6285|
| Four leading game forecasts |99|11.0439→10.9259|64.65→72.73%|67.7779→65.3017|
| Four leading team forecasts |191|9.4630→9.3843|72.77→78.53%|60.9916→59.0273|
| All supported game players |99|14.9482→14.9171|85.86→85.86%|91.5542→90.9135|

Proper scores improve, but individual player and whole-game ranges overcover and four-game-player groups under-cover. Individual QB/RB/WR/TE CRPS all improve modestly. Keep conditional variance as experimental challenger, not a production parameter. Offensive subtotal conditioned on recorded positive snaps and adequate histories; not a full contest score, DNP model, tournament probability, or fresh independent validation. No GPP selection change. 

Three focused Python tests passed. Exact core and tests committed to development; executed full replay, dependencies, 1,605 matched player/group records, hashes and output archived in Library /DFS Model 2.0/Historical Research/NFL_Marginal_Scale_Research_Nov30.zip, libfile_6c25b2ced03481919020e1aaa4db66a2, SHA256 6cb416c210dd950354e86dced4aa097190d314ae4a81feaab768b729195a4ae0. [Private evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/230befd55d43dc70dbbb8fd8397873c2a9645e19/research-evidence/2026-11-30/nfl-marginal-scale-summary.json). Predecessor 5d7b73c passed all seven automated workflows, including corrected exhaustive optimizer regression. Private history fixture exclusions remain applicable. New CI pending. No production or MLB change. 
