# November 30 confirmed role and touchdown probability replays

## NBA starting-role changes

The role-switch challenger uses eight earlier observed same-team appearances with known starter status and at least two in each role. It compares the eight-game minutes mean with a separately estimated mean for a confirmed role different from the previous appearance. Matching prior-game minutes to the projected role would be a different hypothesis. The history archive contains gaps and does not establish an uninterrupted team schedule or all player absences. For historical fitting and grading only, the role recorded at game end represents a perfect role observation. Do not count those records as pre-tip evidence.

Fit the blend on 15 earlier role changes before November 18. The fit selected zero role weight. On 22 held-out role changes across six dates, the selected policy tied the eight-game average at 4.656 minutes MAE. The 0.75 role sensitivity reached 3.956 minutes MAE on the inspected holdout. That weight lost the earlier fit and is not a validated choice.

Reconciled 244 exact contest IDs and the reviewed minutes against the recovered Nov. 27 18:40 pool. Only MIA and NY had five confirmed starters per team. The other teams' unmarked flags did not establish bench roles. Thirty-one of the 34 players in the one verified-role matchup lacked a supported eight-appearance role switch, and three lacked an unambiguous historical identity. **Zero rows supported an independent archived scoring comparison.** Game-day role labels in the recovered file are not a new end-to-end final-lock certification. Keep the executable test, leave live forecasts on the reviewed policy, and collect more timed complete starter lists, reliable roles and actual minutes.

The [private historical role artifact](https://github.com/JakeRobes24/dfs-model-2-history/actions/runs/45811014692/artifacts/15114285801) (ZIP SHA-256 4c1e115c5a803f64b7a99e7c1c386541a12004e2a00061c6b2b201336f308010) supplied the underlying official box archive and the existing ESPN role enrichment. The [private Nov. 27 outcome audit](https://github.com/JakeRobes24/dfs-model-2-history/blob/8549d752ae253e972d09f160dfa6d5cee08be9a5/daily-lineups/2026-11-27/137257-full-pool/full_pool_audit_v2.csv) and original 18:40 checkpoint were joined by exact contest ID, verified team/game and reviewed minutes.

## NFL receiving touchdown calibration

Reuse current target and receiving touchdown rate estimators. Fit the workload and rate policy on weeks 5–12, freeze them, then fit a probability-only count multiplier on weeks 13–18. Score Poisson event probabilities on the next season. Use a fixed grid and favor the identity transform on ties. The count forecasts and fantasy points remain the same. The matched cohort conditions on positive recorded participation and receiving history. It is a retrospective event-probability test, not a contest trial or total-FanDuel comparison.

| Season tested | Earlier fit rows | Calibration rows | Holdout rows | Selected multiplier | Baseline → calibrated Brier score |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2024 | 1,275 | 979 | 2,185 | 1.15 | 0.135362 → 0.135202 |
| 2026 weeks 5–11 | 1,217 | 1,032 | 1,071 | 1.00 | 0.134453 → 0.134453 |

In 2024 the observed TD incidence was 18.08%, against baseline 16.45% and calibrated 18.54%. The 10–25% band improved (859 rows), while under-10% (815) and 25%+ (511) worsened slightly. The earlier 2025 sample selected no recalibration. Do not add another multiplier to the existing direct touchdown shadow capture. The held-out seasons and official inputs overlap earlier project research, so fresh pre-kickoff observations are still required to grade probability bands, receiving totals and full FanDuel points.

## Reproduce

Run the role_signal_replay.py command with --nba the extracted role-enriched official_played_observations.json, --forecast the original Nov. 27 pool_final.csv, --actuals the corresponding full_pool_audit_v2.csv, --nfl-old the frozen 2023/24 source directory, --nfl-recent the 2025/26 source directory, and --output a JSON path. The private receipt preserves SHA-256 inputs and fit, calibration and holdout statistics, including the by-position and probability-band results. The 51-source registry remains in use.
