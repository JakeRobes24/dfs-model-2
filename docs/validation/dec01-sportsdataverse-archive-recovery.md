# December 1 SportsDataverse archive recovery and touchdown tails

Verified the preceding draft `1f724933b4fff489f741f100e843086ae1cf1de8` and private evidence `25af40d768402bd0b115e1954c4e336028931922`. The failed historical acquisition at that head stopped at the 2027 player-box pin. Public release metadata reports replacements for both current-season files, `player_box_2027.csv` at 12:43:49 UTC and `nba_schedule_2027.csv` at 12:44:29 UTC on December 1. The two completed-season pins matched. The tracking API timeouts were a separate finding.

The research workflow now captures published asset IDs, timestamps and SHA-256 digests before download, validates exact bytes, keeps completed-season pins and archives raw inputs and evaluation at the same November 30 exclusive cutoff. Neither a rotating upstream asset nor an expired redirect can silently change a frozen input. Offline replay still supports both static profiles. Replaying a rolling archive requires an independently preserved ZIP SHA-256 as well as matching inner files. The output identifies a new observed capture and is never used as live projection evidence.

## Saved archive reproduced

Using the exact successful November 30 20:10 UTC profile ZIP and pinned digests, all **10,394 training** and **2,462 later** player-game identities reproduced with identical aggregate evaluation. Some rates differ by floating-point roundoff between Python versions. The original successful capture, checksums and offline replay outputs are preserved. Use this command with the original downloaded ZIP.

```sh
python nba_hoopr_history.py --profile nov30-2010z \
  --archive NBA_SportsDataverse_20261201_Pinned_Replay.zip \
  --archive-sha256 a52176e02a8463ef663e920f3f4cb84c56f70ec310da75fcbb26566807227b61 \
  --output replay-output
```

Completed the participation and production replay on that exact saved input. Explicit DNPs count as zero and unresolved players remain excluded from error grading. The participation-only benchmark used **3,932 resolved** rows over 28 later dates. Equal-date Brier moved from **.08761 to .08635**. The production benchmark used **3,929 resolved** player-games across the same 28 dates.

| Holdout production test | Equal-date FD MAE |
| --- | ---: |
| Six-game baseline | 7.36527 |
| Participation update alone | 7.33283 |
| Played-minutes update alone | 7.32868 |
| Combined | 7.29885 |

The earlier fit selected 25% recent playing-time weight and zero recent production-rate weight. Participation weight had already been examined on this history. The improvement is preliminary and supports freezing a prospective challenger. DAILY and live weights remain the operational baseline.

## NFL multi-touchdown scoring tail

Reran the frozen field-position touchdown research with a new two-or-more-event grade. Fit weights continue to use the earlier any-touchdown Brier score. Holdout inputs, years and game support are unchanged.

| Channel | Later player-games | 2+ touchdowns | Pooled overall-rate Brier | Raw field-position Brier | Smoothed location-share Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rushing | 434 | 17 | .03574 | .03732 | .03599 |
| Receiving | 678 | 22 | .03175 | .03343 | .03207 |

Overall-rate estimates held up better on the rare tail in both channels. This does not validate absolute ceiling or lineup probabilities. The field-location and existing high-value opportunity work remain separate shadow methods. Keep original NBA and NFL priorities, RC1 acceptance and prior unresolved evidence in the roadmap. [Private recovery receipt](https://github.com/JakeRobes24/dfs-model-2-history/blob/main/project-control/2026-12-01-sportsdataverse-archive-recovery.md)
