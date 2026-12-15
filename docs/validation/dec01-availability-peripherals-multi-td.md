# December 1 availability and production validation

Development started from exact model tree `9c15e2248245d068aad4157cd67328151a128689` at `0700c831fadc7dea3103c524c8e372f3b4a938b9`. No model weights, registry entries, production settings or historical score files were replaced.

## Availability and deadline controls

- NBA uses the RotoWire capture time for reported confirmed starters. A separate receipt matches an entire five to exact contest IDs on the same team and matchup. It reports missing, stale, duplicate, disputed, or post-tip coverage and separates it from official league availability and FanDuel entry confirmation. The provider freshness threshold is five minutes. A late page response does not backdate that observation.
- NBA requires a unique, timezone-aware schedule row for each game before declaring league lock coverage complete. A known start still prevents generating fresh candidates when another schedule row is ambiguous. Earlier same-session candidates only satisfy the final-15-minute precondition for the exact contest and DAILY bytes.
- In NFL staging, dated review bundles must match the current slate. The shared game-day status reviewer rejects a publication more than 24 hours old even when the operator just retrieved it. Caller attestation and current FanDuel lock state remain separate checks.
- Changing simulation evidence invalidates the dependent portfolio receipt. A restart or projection change cannot leave an older portfolio result attached to new draws. The SportsDataverse acquisition has one recovery attempt for an expired signed URL without changing the pinned size or digest.

NBA.com labels its public daily lineup board as projected. The league rule calls for clubs to provide starters to scorers before a game. Neither fact supplies a dated, confirmed five for a particular FanDuel game. Continue collecting current starter and game-day inactive evidence for the hosted RC1 trial. [NBA daily board](https://www.nba.com/players/todays-lineups) · [NBA starting lineup rule](https://official.nba.com/rule-no-3-players-substitutes-and-coaches/)

## November 30 NFL availability recovered

Both clubs and the league published game-day reports before the 8:15 p.m. Eastern scheduled kickoff. Exact joins to all 51 original contest rows mapped two official inactive emergency quarterbacks, Haynes King (CAR) and Easton Stick (TB). Club reports also establish A.J. Dillon had been waived, Jalen McMillan remained on injured reserve, and Ja'Tavion Sanders was active. All five were outside the archived 22-player optimizer scope, so these updates do not alter the previous MVP sensitivity replay. An omitted name on an inactive list does not establish active status. The publication times and original model observation time are distinct. The latter is still unverified. [Buccaneers report](https://www.buccaneers.com/news/bucs-panthers-inactives-sirvocea-dennis-ruled-out-monday-night) · [Panthers report](https://www.panthers.com/news/week-12-inactives-at-tampa-bay-two-defensive-starters-out-against-bucs) · [NFL report](https://amp.nfl.com/news/week-12-monday-night-inactives-carolina-panthers-at-tampa-bay-buccaneers)

## NBA rebound and assist team volume

Use both exact official game boxes and reject incomplete player-minute totals. Normalize completed team totals to regulation-equivalent counts and freeze the same 75% six-game and 25% two-game personal minutes for every policy. Compare the personal per-minute rate with a player rate conditioned on observed team opportunity volume. The forecast team volume uses a 75/25 blend of the team's previous six observed totals and the opposing team's previous six observed allowed totals. The last six observed boxes for both clubs must verify and precede the target date. These are realized team rebounds and assists used as historical proxies. Tracking-based rebound chances and potential assists, and uninterrupted official schedule proof, were unavailable in the input.

The official archive yielded 207 verified games and 754 paired played records. The earlier fit used 202 rows across seven dates and selected weights 1.00 for rebounds and 0.75 for assists. The later test starts November 15 and includes **552 rows across 46 games and 11 dates**.

| Later equal-date MAE | Personal rate | Earlier-fit team volume |
| --- | ---: | ---: |
| Rebounds | 2.0746 | 2.0760 |
| Assists | 1.4810 | 1.4781 |
| Rebounds plus assists in FanDuel points | 3.6839 | 3.6894 |

Do not enable team volume in live projections. The assist change is too small to support use and the combined score worsened. Preserve the method for comparison with independent pre-tip tracking opportunities at fixed reviewed minutes.

## NFL two-or-more offensive touchdowns

Join rushing and receiving forecasts on exact RB, game and team. Fit each workload and rate on weeks through 12 of the earlier season with only earlier same-season team/player records for each prediction. The two means sum to the same expected total TDs across the tested count distributions. On later weeks in the earlier season select one count dispersion using the two-or-more event, then evaluate the frozen fit in a later season. The flat comparator uses the earlier calibration incidence. NFL passing, return and defensive scores are outside this test.

| Later season | Paired RB games | 2+ TD games | Flat Brier | Poisson Brier | Dispersion Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2024 | 659 | 45 | .063643 | .060221 | .060366 |
| 2026 weeks 5–11 | 307 | 29 | .085769 | .080844 | .080716 |

Both calibration blocks chose the largest tested dispersion, 2.0, from 22 and 28 events. Dispersion worsened the overall 2024 score and the low-forecast band of both holdouts. The Poisson challenger beat the flat baseline in both cohorts. Retain it for prospective contests with exact pre-kickoff provenance and enough multi-TD events to grade bands. Do not change reviewed points, count means, touchdown weights, or production ceiling assumptions. This is a new endpoint on reused conditional-played historical data, with zero target stats used in forecasts.

## Reproduce

Run `python nba_team_peripheral_replay.py <official_played_observations.json> --output nba.json` and `python nfl_multi_td_replay.py --older <frozen-2023-24-directory> --recent <frozen-2025-26-directory> --output nfl.json`. The [private December 1 research evidence](https://github.com/JakeRobes24/dfs-model-2-history/tree/main/research-evidence/2026-12-01/availability-and-predictive-replays) records source hashes and numerical outputs. The source registry and November 29/30 unresolved queues remain active. Hosted and exact final-lock verification remain RC1 acceptance items.
