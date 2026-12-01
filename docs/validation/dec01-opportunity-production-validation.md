# December 1 opportunity and production validation

## NBA participation and expected minutes

Rebuilt each player history from the saved SportsDataverse rolling release ZIP. The evaluation cutoff is December 1 exclusive. Explicit DNPs have zero fantasy points and minutes, while missing target identities remain unresolved. The benchmark is a six-game box-score average. The fixed challenger weights the last two games at 25% for participation and played minutes, holding production per minute at its six-game value. Both policies are dated historical challengers. The comparison uses a single common sample within each window.

The directional challenger fit on dates before January 19, 2026. It chooses a participation weight by equal-date Brier loss separately for declining and improving participation. Fit support was 1,287 and 1,409 resolved player-games. Both selected 25%, so the challenger exactly reproduces the fixed policy. The older fit window and four evaluation windows are disjoint.

| Held-out dates | Resolved player-games | FD MAE, baseline → fixed | Minutes MAE, baseline → fixed | Participation Brier, baseline → fixed |
| --- | ---: | ---: | ---: | ---: |
| January 19–April 12 | 8,168 | 8.213 → 8.151 | 5.963 → 5.846 | .10581 → .10365 |
| October 31–November 14 | 1,939 | 7.393 → 7.336 | 5.300 → 5.191 | .08796 → .08691 |
| November 15–29 | 1,990 | 7.337 → 7.262 | 5.123 → 4.993 | .08711 → .08560 |
| November 30 | 115 | 7.495 → 7.414 | 5.541 → 5.336 | .10338 → .10380 |

Metrics use equal date weighting. The fixed policy has previously been inspected on this history. There is no recovered November 30 exact contest-pool or DAILY comparison in these box inputs. The fixed challenger remains useful for prospective testing against both original DAILY and reviewed model values on the same eligible identities. Preserve unresolved identities, availability evidence, conditional played minutes and the actual outcome separately.

```sh
python nba_hoopr_history.py --profile release --cutoff 2026-12-01 \
  --archive NBA_SportsDataverse_20261201_Rolling_Capture.zip \
  --archive-sha256 379e1df457a0bd7e07a5225bfb28d245750ae231db00f3137a776cc576da629c \
  --output nba-opportunity-replay
```

## NFL workload and efficiency

Choose the last-two opportunity count weight from 2025 count MAE. Separately choose the prior NGS efficiency weight from 2025 outcome MAE conditional on already observed historical opportunity counts. The holdout forecasts use forecast volume in all four policies. A separate actual-volume diagnostic isolates efficiency after outcomes arrive.

The narrow benchmark requires four earlier tracked games and a tracked target game. The expanded benchmark uses four earlier schedule-matched counting-stat games and at least two tracked prior games. It adds the expected-minus-observed NGS adjustment only on the supported share of prior opportunities. Target-week tracking availability is used only to describe the graded sample. Explicit zero across the graded component is usable when other counted offensive activity establishes participation. Missing rows or no observed offensive opportunity cannot establish either activity or zero.

| 2026 weeks 5–11 | Rows, narrow → expanded | Expanded counting baseline MAE | Workload only | Efficiency only | Combined |
| --- | ---: | ---: | ---: | ---: | ---: |
| QB completions | 136 → 147 | 5.049 | 5.129 | 4.992 | 5.087 |
| RB rushing yards | 66 → 155 | 30.295 | 29.977 | 29.141 | 29.062 |
| WR/TE receiving yards | 97 → 399 | 30.258 | 30.258 | 29.728 | 29.728 |

Rushing combined improved five of seven weeks on expanded support. The narrow rushing comparison still worsened from 29.583 to 30.074 yards, despite the actual-carry diagnostic improving from 22.813 to 21.632. Receiving improved six of seven weeks in the expanded benchmark, with gains on 269 WR rows and 130 TE rows. No receiving RB met support. For rushing and receiving most of the expanded gain came from players without a tracking row that week. That target-week label is retrospective and cannot drive a live adjustment. QB efficiency alone improved five of seven weeks, while applying the fitted recent pass-attempt weight made the combined result worse.

Retain rushing, receiving and QB completion efficiency as shadow variants. Reject the reviewed QB recent-volume modification. Require frozen forecasts with known publication timestamps, a broader eligibility universe with explicit absences and role changes, and paired comparisons against original DAILY and the existing injury-aware workload. These historical outcomes already informed development. There is no automatic score weighting or production change. Source lineage, registry and all previous RC1 gates still apply.

```sh
python nfl_nextgen_research.py --archive Dec01_NFL_NGS_Proof.zip \
  --archive-sha256 aefca73b96ec974759cdf396883aeb1f3d9c342880b5750c3594040c979bfa31 \
  --output nfl-opportunity-replay
```

The offline NGS path checks the archive fingerprint, validates individual source bytes and reproduces the release asset selection and normalized CSV fingerprints. It derives pairs from saved source bytes without reading the prior forecast or outcome summaries as input.
