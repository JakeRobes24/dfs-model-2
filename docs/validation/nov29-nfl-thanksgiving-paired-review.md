# November 29 NFL Thanksgiving paired forecast sensitivity
Continuation of fe89a95578893bb16dedc42465f9f8c010f87d97; its NFL, NBA and full regression workflows passed (46230126737, 46230126828, 46230126726). Read the private archived Work evidence at history commit 05dad4f0aafab519486da75e474facf3cb77aed2, ZIP blob f7faba3d3ea1691255c6432660022b8edc69de75. Recomputed exact paired CSV records using JavaScript, not new upstream acquisition. No weights promoted, no NBA or live scoring edits.

## Full-score forecast comparison
40 played matched offensive players with a four-earlier-game history, out of 66 played with DAILY. Fixed descriptive 50/50 DAILY/history blend not fitted. Errors are forecast minus actual in signed comparisons.
| Position | N | DAILY MAE | History MAE | Half blend MAE |
|---|---:|---:|---:|---:|
| QB |5|8.212|10.752|8.809|
| RB |9|10.4333|8.6028|8.8181|
| WR |18|4.4333|4.3097|4.2688|
| TE |8|3.9500|4.2688|4.0219|
| All |40|6.1590|6.0728|5.8105|

Game exclusion sensitivity, no refit:
| Excluded | Remaining N | DAILY | History | Half blend |
|---|---:|---:|---:|---:|
| CHI@DET |26|5.7669|5.4825|5.1607|
| PHI@DAL |32|5.4881|6.0155|5.5190|
| KC@BUF |22|7.5982|6.8536|7.0025|

The overall advantage is not robust to game exclusion. Shared game conditions, only three games, and conditional participation preclude independent statistical confidence or promotion.
4for4 common 13-player subset: DAILY 9.6508, history 9.8335, half blend 8.8371, 4for4 8.3708. Excluding Emmett Johnson (largest DAILY/history disagreement) leaves 12: 9.3300/10.1279/9.2735/8.8850. External estimate better in this small sample even excluding largest conflict; no broad provider superiority or assumption of source independence.

## Fixed prior-season expected-opportunity policy
Previous Nov28 chronological transfer weights (receiving .75 expected, rushing 1.0 expected) reused without fitting.
| Channel | N | DAILY | Actual history | Expected history | Fixed prior blend |
|---|---:|---:|---:|---:|---:|
| Receiving |28|4.3048|4.5696|4.3614|4.3358|
| Rushing |10|6.0169|4.7150|5.6436|5.6436|
Receiving fixed blend loses to DAILY overall; rushing fixed blend improves on DAILY on all three leave-one-game-out subsets (but not in KC@BUF individually). Rushing actual-history wins overall. Route common 27: receiving FD DAILY 4.2761, actual history 4.4269, expected history 4.4054, fixed blend 4.3302, route expected 4.6513, route blend 4.5253. Targets DAILY 1.9296, prior volume 2.0463, route volume 2.1946. Route data useful for role research, not sufficient to replace live target or total forecasts. Components are not complete FD scoring. Earlier source publication chronology and common-support selection limitations inherited from archive.

New research CLI: python nfl_thanksgiving_paired_review.py /path/to/nfl-sunday-validation.zip. It validates same-contest IDs, four prior season games, team/position and identical component windows, finite numbers and common support; reports game exclusion and fixed reference sensitivity, records archive SHA256. Python exact ZIP replay and new CI pending; synthetic tests supplied, no claim of executed local Python tests. Keep incumbent live scoring unchanged. Next development: prospective role evidence acquisition, missing DAILY coverage, defensible current-week weather/market context, archive replay and broader matched source comparisons. Preserve all NBA lessons and defer MLB.