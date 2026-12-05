# December 1 NBA tracking coverage and prospective forecasts

## Actual acquisition and coverage

The official historical workflow independently captured **355 counting-box player-games across all 17 final games** of November 29–30 using the public NBA game pages. The public liveData route failed in the tested capture, and the direct Stats tracking, passing and hustle endpoints still returned zero usable player-game rows. The adapter preserves source and attempt receipts by route. Counting boxes no longer depend on a successful optical response, so any separately acquired passing or hustle rows can join to verified identities. [Official capture](https://github.com/JakeRobes24/dfs-model-2/actions/runs/46697774557).

SportsDataverse published two distinct shot archives via ESPN and NBA Stats play-by-play. The digest-verified release archive contains 298,411 and 67,996 ESPN event rows, and 234,876 and 51,820 NBA Stats chart rows for seasons ending in 2026 and 2027. Raw event totals include differing shot and season scope. Through November 30, the ESPN chart exactly reconciled attempted and made field goals for **6,419 of 6,706** played counting rows, totaling 49,856 matched attempts. Across the 17 newer official games, the NBA Stats chart matched all **181 positive-attempt players** in nine games and none of 159 in eight games. All 17 remain in the coverage denominator. The remaining 15 official rows had zero FGA, outside that positive-shooter comparison. The missing NBA Stats games are absent from the captured asset. Never treat a zero coverage field as player production. [Source capture](https://github.com/JakeRobes24/dfs-model-2/actions/runs/46697774832) · [Published shot frame](https://hoopr.sportsdataverse.org/articles/nba-college-basketball-shot-charts.html).

NBA House player pages display dated potential assists, rebound chances, touches, drives, passes, catch-and-shoot attempts and deflections. Its terms restrict automated scraping and bulk copying, so use individual observations manually or obtain an authorized feed. As a manual cross-check, Isaiah Joe's November 30 line shows 12 potential assists, nine rebound chances and 46 touches. His preceding two rows averaged six potential assists, 6.5 rebound chances and 37.5 touches. Converted assists rose to 10 of 12 from seven of 12 combined. Both opportunity and conversion contributed to the result. The observed box and tracking rows do not establish a knowable pre-lock attribution or a new teammate-absence coefficient. [Isaiah Joe's player log](https://nbahouse.net/isaiah-joe) · [NBA House terms](https://nbahouse.net/terms).

Shot locations do not identify defender distance, optical tracking, contested rebounds, potential assists or proprietary shot quality. Keep NBA Inside the Game, Synergy, Hawk-Eye, Gravity, Handle Score, player matchup and optical opportunities listed for an authorized dated acquisition path. A replayed public feature, leaderboard or single-game display does not establish bulk, point-in-time coverage. [NBA terminology](https://www.nba.com/news/inside-the-game-stat-glossary).

## Shot-location accuracy

The ESPN replay removes free throws and verifies per-player official box attempts and makes before training. Distances use the published court frame and a separate heave category. All forecasts use four consecutive earlier team games, with the target player and same-date games excluded from the league reference. Fit reference strengths and recent FGA weight on 12,451 earlier player-games. Measure error on 2,843 later player-games across 32 dates using the same rows and projected FGA.

| Forecast | FG makes MAE | FG makes MAE at actual volume, retrospective |
| --- | ---: | ---: |
| Personal four-game rates | 1.8769 | 1.1925 |
| Shrink toward league rate | 1.8251 | 1.1006 |
| Shrink toward league rate by prior shot locations | 1.8193 | 1.0865 |

Recent attempts fit to zero. The location prior improved only 0.0058 makes over generic pooling at forecast volume. Preserve generic shrinkage and location sensitivity as research. Match fresh published observations and pregame forecasts before evaluation against the incumbent component forecasts. No full fantasy-score transfer is supported by this replay.

## NBA daily preview integration

The established extended rotation step records rank for consecutive prior team games only while the dated schedule remains verified. The 25% recent participation and playing-time challenger uses six exact boxes, stable player identities and explicit absences where needed. It retains participation, conditional played minutes, expected minutes, six-game production rate and unconditional FanDuel points in the existing immutable pre-tip full-pool export. DAILY and adjusted points and minutes are archived beside it. Owner post-slate grading separates played-only and explicit-DNP support, reports pair coverage, and checks the frozen numeric values against original saved features. A missing or ambiguous player row stays unsupported. Same-declaration-date evidence is exploratory.

The live displayed forecasts and optimization policy do not consume the challenger. Complete prospective comparison and the hosted authenticated backup, recovery, official availability and final-lock acceptance remain open.

## NFL coverage as a forecast-time feature

On the saved nflverse NGS archive, test whether the share of the prior four games' opportunities that have verified NGS rows should alter the efficiency weight. Fit separate weights before the later season using a 75% split and use the fixed policy where earlier support is small. The choice depends only on prior coverage. Later target coverage is recorded separately and never gates a forecast. QB and receiving efficiency policies reproduced the fixed forecasts on 147 and 399 player-games respectively. The rushing coverage fit worsened from 29.1406 to 29.1983 yards MAE on 155 rows, with the largest deterioration among the 20 low-coverage players. Reject the new coverage-conditioned weights. Retain the earlier fixed efficiency variants for prospective comparison with injury-adjusted workload. No scoring change.
