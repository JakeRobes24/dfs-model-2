# November 30 NBA and NFL production challengers

The development checkpoint resumes joint NBA and NFL modeling after the November 29 attribution work. The new forecast functions and replay commands run separately from live slate scoring. The private November 29 v14 and v15 archives passed ZIP and member-digest checks. The 17-actual November 20 regression fixtures came from the verified Session 3 archive. The complete local suite passed 1,047 tests and 12 subtests, including historical SQLite backup, restore and local Streamlit integration. Hosted owner history access was outside this run.

## NBA six-component projection

The challenger estimates points from projected shot opportunities (field-goal attempts plus 0.44 times free-throw attempts) and scoring per opportunity. It accepts a separately sourced shot-volume projection. Rebounds, assists, steals, blocks and turnovers each get a separate rate and shrinkage fit. The replay uses a four-game same-team personal window, excludes incomplete and duplicate windows, and pools only prior-day peers, excluding the player being forecast. These are observed game windows. The archive has gaps and does not establish consecutive team-game coverage. The historical replay provides no independently projected shot volume or known target role.

The official November historical archive contains 4,841 observations. Fit six shrinkage strengths on 1,397 qualifying rows before November 18 and froze them for 902 rows across eight dates through November 25. Component strengths in points, rebounds, assists, steals, blocks and turnovers order were 200, 25, 50, 200, 0 and 100 (opportunities for points and minutes for the remaining components).

| Held-out NBA metric | Four-game mean | Existing pooled-history benchmark | Six-component challenger |
| --- | ---: | ---: | ---: |
| FanDuel point MAE | 8.350 | 8.065 | 8.099 |
| Points MAE | 5.200 | | 5.100 |
| Rebounds MAE | 2.139 | | 2.106 |
| Assists MAE | 1.618 | | 1.593 |
| Steals MAE | 0.847 | | 0.787 |
| Blocks MAE | 0.565 | | 0.565 |
| Turnovers MAE | 1.056 | | 1.027 |

The new model beat the four-game mean on six of eight dates and the pooled-history benchmark on three. On 72 common November 29 players across five games, original DAILY scored 9.515 MAE, the archived 3:30 p.m. reviewed forecast 7.347, the challenger at reviewed minutes 7.783 and the 20% challenger blend 7.357. Excluding one in-game injury gave 7.033 for review and 7.037 for the blend on 71 rows. Among the 99 archived component matches, six lacked a unique team and player history match and 21 lacked sufficient prior history. Some histories ended as early as November 19. The contest forecast receipt is an afternoon snapshot with unresolved final-lock certification. Keep the six-component method as an experimental basis for verified shot, rebound-chance, potential-assist and role inputs. Reject both the stand-alone replacement and the fixed 20% blend for live use on this evidence.

## NFL receiving production and touchdown probability

The challenger implements targets × catch probability, catches × yards per reception, and catches × touchdowns per reception. Rates use earlier player and position peer counts with separate shrinkage denominators. Expected receiving touchdowns imply an approximate any-touchdown probability using a Poisson mean. The ablation applies the same Brier-score fitting criterion to the existing direct touchdowns-per-target model and holds the yardage and reception predictions fixed. The earlier rate and team share method keeps the same workload forecast across all three research methods. Every holdout method uses the same matched, played RB/WR/TE rows. The scoring comparison covers receiving yards, half-point receptions and receiving touchdowns.

| Test sample | Training rows | Holdout rows | Four-game MAE | Existing rate MAE | TD-calibrated MAE | Coherent MAE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2023 to 2024, 14 test weeks and 208 games | 2,254 | 2,185 | 3.843 | 3.737 | 3.672 | 3.674 |
| 2025 to 2026, seven test weeks and 99 games | 2,249 | 1,071 | 3.959 | 3.874 | 3.789 | 3.792 |

Coherent touchdown Brier score improved from 0.1528 to 0.1354 in 2024 and from 0.1563 to 0.1339 in 2026. Direct touchdown calibration reached 0.1354 and 0.1341, explaining most of the gain. Touchdown count MAE rose slightly. The strength selected 160 pseudo-opportunities, the top of the tested grid. The 2026 weeks were already examined in earlier project research. The older seasons extend the transfer test but use later published stat and identity archives, with no recovered historical projection receipts.

The pre-November 29 rates applied to exact archived DAILY target projections gave an additional replay on 83 RB/WR/TE from nine games. Receiving subtotal MAE was 3.155 for original DAILY components, 2.903 for the historical incumbent rates, 2.906 for direct touchdown calibration and 2.920 for the coherent challenger. Touchdown Brier was 0.1451, 0.1346, 0.1272 and 0.1272, respectively. The archived adjusted total does not preserve a comparable receiving subtotal. Keep direct touchdown calibration as the simpler shadow candidate and coherent receiving as an alternative. Repeat against timed contest receipts and complete scores before considering scoring changes. The prior NFL joint workload/efficiency replay also reproduced its published 1,071-row baseline and joint subtotal exactly.

## Reproduction and handoff

From the draft development checkout, run the commands below with the resolved, extracted evidence files. The verified NBA league-wide ZIP came from private workflow artifact 15111472254. The November 29 v14 ZIP supplies the two contest CSVs. The NFL v14 replay uses the saved snap and pressure package as the prior archive. The older 2023/24 inputs come from the public nflverse releases and were frozen with per-file hashes. All 50 historical registry entries remain available, with the nflverse release family added as an advisory historical source.

```sh
python nba_component_projection.py official_played_observations.json \
  --train-before 2026-11-18 --cutoff 2026-11-26 \
  --contest nba_component_replay.csv --contest-day 2026-11-29 \
  --output nba-component-replay.json

python nfl_coherent_receiving.py nfl-2023-2024-inputs \
  --train-year 2023 --test-year 2024 --output nfl-coherent-2024.json

python nfl_coherent_receiving.py nfl-snap-pressure-inputs \
  --train-year 2025 --test-year 2026 --week12-contest nfl_workload_replay.csv \
  --output nfl-coherent-2026.json
```

For the next prospective NBA capture, freeze the eligible pool, DAILY, exact reviewed minutes and component forecasts, the candidate ranges, player aliases, active roles, and observation/source times before lock. Capture independently projected shot volume and confirmed lineup changes where available. Run the current projections for the slate and preserve the component shadow separately. Compare ordinary outcomes and in-game injuries on the same common support after the games.

For the next prospective NFL capture, freeze original DAILY targets and components, the incumbent receiving subtotal, direct touchdown calibration, coherent receiving, current routes and snap evidence, and source/cutoff times. Keep both historical-rate variants beside the live model. Check event calibration by position and opportunity band and require multiple future slates, including single-game, before promotion. The open November 29 reconciliation queue stays tied to new authoritative outcomes or lock receipts. Preserve top finishers, all entered and personal lineups, and candidate intervals as they arrive. Hosted history verification, new workload and injury methods, passing and rushing expansion, and portfolio simulation calibration are still outstanding.
