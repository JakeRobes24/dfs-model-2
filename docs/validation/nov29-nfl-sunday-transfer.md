# NFL Sunday transfer validation — 2026-11-29
Research only. NBA, live NFL scoring, UI, model weights, and deployment unchanged.

Continuation: dev/nov26-consolidated-validation at 575cdef93cbf3ee16228f9bf2bb4f83038fb8948. Evidence: private history commit 05dad4f0aafab519486da75e474facf3cb77aed2, research-evidence/2026-11-29/nfl-sunday-validation.zip (Git blob f7faba3d3ea1691255c6432660022b8edc69de75). Exact archived CSV rows independently evaluated in JavaScript, Python implementation tested locally on 13 synthetic cases. The Python CLI has not yet been executed against the actual private ZIP; verify replay before claiming end-to-end Python reproduction.

## Workload transfer
Per metric: 77 training transitions/59 games in 2025, 39 evaluation transitions/33 games in 2026. Fit only 2025 by MAE over {0,.25,.5,.75,1} last-game weight with lower weight tie-break, evaluate frozen weights on 2026. Four-game average is the comparator.
| Metric | Frozen weight | 2025 MAE grid | 2026 four-game | 2026 last-game | 2026 frozen |
|---|---:|---|---:|---:|---:|
| Carries | 0 | 1.7890,1.7914,1.8945,2.0966,2.3377 | 1.9167 | 2.2821 | 1.9167 |
| Offensive snaps | .25 | 10.4156,10.2094,10.7532,12.0081,13.9221 | 6.8269 | 14.2821 | 7.4247 |
| Targets | 0 | 1.7955,1.8076,1.8718,2.0252,2.2078 | 1.8590 | 2.6667 | 1.8590 |
Do not promote last-game carry-forward or trained weight. Sample conditional on archived handoff selection and played outcomes, not all injury beneficiaries. Earlier availability/collection chronology unverified. The 2026 sample was previously inspected; not untouched prospective validation. Do not interpret distinct games as independent statistical observations.

## Touchdown models
1057 paired player-game observations (2026 weeks 5–11), event prevalence .25544. Brier scores: historical event .207959, flat opportunity rate .170744, zone-specific opportunity .172378. Flat better in five of seven weeks, zone better in weeks 8 and 11. All-week mean forecast .25047/.24819/.24440. Zone model not promoted; no refit to evaluation outcomes. These are scoring-event probabilities, not full fantasy-point forecasts, and historical capture chronology requires review.

## First-read source conflict
Published FTN/nflverse dictionary says code 0 is primary read (https://nflverse.r-universe.dev/nflreadr/doc/dictionary_ftn_charting.html). Upstream issue #325 (https://github.com/nflverse/nflreadr/issues/325) is listed open and raises incompatible observed code distributions; actual issue discussion could not be retrieved directly in this session. Work's archived external comparison also shows disagreement. Keep numeric first-read inputs research-only; no code remapping based on guesses. nflverse participation data since 2023 is published after postseason, not a current-season route feed (https://nflreadr.nflverse.com/articles/nflverse_data_schedule.html). Preserve source independence and exact-play matching gates.

Run `python nfl_sunday_transfer_review.py /path/to/nfl-sunday-validation.zip`. CLI verifies season/week ordering, matching teams, finite nonnegative workloads, unique keys, minimum game coverage, paired binary probabilities, and ZIP member uniqueness/size; records SHA256. Does not independently establish original upstream publication timestamps or fixture integrity beyond input hash. Next: exact archive CLI replay, full regressions, verify independent workload and source evidence, build prospective NFL capture with contest and DAILY when supplied. Preserve existing NBA baseline.
