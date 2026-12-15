# December 1 historical NBA participation results

Verified run https://github.com/JakeRobes24/dfs-model-2/actions/runs/46602841947 on e4d929af97febbd47f0e97db78d32317bcd307d2. Artifact https://github.com/JakeRobes24/dfs-model-2/actions/runs/46602841947/artifacts/15464092810 (14-day retention). Artifact SHA256 62b21346a43bdc965aea999424671a0cec6f7a15acb818213a11ca3d0e9f74b5.

Six prior complete team boxes, explicit roster identity and at least one prior played game. No target starter, injury or availability inputs. Earlier season 18,746 forecasts / 17,517 resolved / 1,229 unresolved / 2,578 explicit DNPs, 154 dates. Later season 4,136 forecasts / 3,932 resolved / 204 unresolved / 511 explicit DNPs, 28 dates.

| Metric (equal date) | Earlier baseline | Earlier fitted | Later baseline | Later fitted |
|---|---:|---:|---:|---:|
| Participation Brier | .100070 | .098038 | .087610 | .086347 |
| Unconditional minutes MAE | 5.694015 | 5.647333 | 5.209214 | 5.155528 |

Earlier fit 25% recent-two participation, 75% prior-six. Later recent-DNP subgroup 1267 resolved, Brier .220488 to .217198; minutes MAE 5.850102 to 5.698323. Improvements modest; missing target identities may be nonrandom, and repeated inspection of later season limits prospective inference. Secondary ESPN historical lineage, not a full contest pool or injury prediction. No automatic scoring or live availability promotion.
