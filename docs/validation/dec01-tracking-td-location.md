# December 1 NBA tracking and NFL touchdown location

Continued the exact verified development tree at `b376dfdb71e446f8015afb5a1491532ee4031017`. Its ten GitHub workflows passed. These comparisons are shadow research. DAILY, existing score weights, ownership and roster objectives stay unchanged.

## NBA acquisition

The repeatable historical runner requests one to three completed Eastern dates, saves attempted official URLs and fingerprints accepted payloads. It uses final NBA schedule game IDs, exact matching tracking and traditional minutes, same-game hustle identity and exact one-game passing joins. A passing response must confirm the requested single-date totals. Missing or invalid responses remain explicitly unavailable. The GitHub audit is separate from the application and uses public endpoints without authentication or alternate proxies. NBA.com, NBA Stats, the nba_api endpoint descriptions and Inside the Game/AWS/Hawk-Eye have related provenance. Treat them as a league data family.

| Data | Evidence and use |
| --- | --- |
| Rebound chances, touches, passes, shot contests, defended rim shots | Exact archived official tracking/traditional joins. Use earlier player/game rows for rate research. Coarse shot-contest splits do not measure Shot Difficulty or expected field-goal percentage. |
| Potential assists and hustle | The new capture tests dated passing totals and official hustle responses. Prior NBA House potential-assist coverage remains sparse and requires exact final counting checks. Deflections and defended shots are opportunity proxies, neither serves as the denominator of a nested steal/block conversion rate. |
| Shot Difficulty, Gravity, Handle Score | Public feature and leaderboard pages plus individual Blueprint games are available. The Nov. 2 Heat–Lakers Blueprint displays shot xFG and defender distance, with its opening Wiggins miss independently matched to the clock and outcome. Bulk acquisition, raw coordinates, pregame vintages and numerical cross-checks for Gravity and Handle Score remain open. |
| Synergy play types | Public NBA pick-and-roll and team play-type dashboards disclose participation filters. A missing player is unknown. Record matchup-specific offensive and defensive volume before testing. |
| EPM, RAPM, RAPTOR, BPM, LEBRON, ShotQuality | Two reviewed reference entries added without scoring weights. Dunks & Threes showed a dated expected board with minutes, usage and per-100 rates, and describes historical model refits. Basketball-Reference documents a box-score impact rate. Historical RAPTOR files exist, with the linked latest export reported stale. Basketball Index advertises free daily LEBRON and rotation views, with separate premium tools. Repeatable numerical exports for LEBRON, RAPM and ShotQuality, exact dated versions, and out-of-sample value remain open. |

[Official tracking fields](https://github.com/swar/nba_api/blob/master/docs/nba_api/stats/endpoints/boxscoreplayertrackv3.md) · [NBA glossary](https://www.nba.com/stats/help/glossary) · [NBA Inside the Game](https://www.nba.com/inside-the-game) · [NBA Synergy](https://www.nba.com/stats/players/ball-handler) · [Current expected EPM](https://dunksandthrees.com/epm) · [EPM revisions](https://dunksandthrees.com/whats-new) · [BPM](https://www.basketball-reference.com/about/bpm2.html) · [LEBRON access](https://www.bball-index.com/data-tools-package/) · [Blueprint](https://www.nba.com/inside-the-game/blueprint/0022600172) · [Play-by-play cross-check](https://www.basketball-reference.com/boxscores/pbp/202611020LAL.html)

## NBA chronological component replay

Used the 218-game complete official calendar from the saved 30-date archive, kept earlier observed gaps, joined 101 exact archived box pairs and got 1,863 player-games. Exact touch, pass and rim attempts are available on all joined player rows. Both contested and uncontested shooting counts reconcile to traditional makes and attempts on 1,646. Forecast pairs require four consecutive earlier scheduled team games at common prior minutes or prior shot volume. Normalized observed tracking can grade a game without entering its prediction. Fit only before Nov. 17. The archive overlaps earlier studies, and these are new endpoints on that support.

| Nov. 17 onward | Matched n | Personal four-game MAE | Pooled generic MAE | Tracking-aware MAE |
| --- | ---: | ---: | ---: | ---: |
| Blocks at common minutes | 195 | .5011 | .5011 | .5494 |
| Field goals at common attempts | 101 | 1.8195 | 1.7006 | 1.6964 |

Block reference used earlier peer groups binned by defended rim attempts per minute, with no assumption that a block must be one of those tracked attempts. Reject that role transfer on current evidence. The shot comparison pooled make rates using prior personal contested/uncontested shot mix. Generic shrinkage supplied nearly all the improvement. Keep this small incremental effect in shadow and test with a larger chronological sample, explicit shot types and independently timestamped forecasts. Neither comparison establishes total fantasy accuracy or a minutes change.

## NFL expected touchdown conversion

Reuse the original SHA-verified public play-by-play and player weekly archive. Require reconciled total opportunities and touchdowns, explicit field position and valid play statistics. Kneels reconcile to official carries without entering competitive rushing location. Compare overall pooled rate, separate rates in inside-five/6–20/outside-twenty bands, and the same location-specific rates with earlier position pooled location shares. All three preserve the same forecast total opportunities. Train on 2025, freeze weights, and grade 2026 through week 11. Four earlier complete team games, no target opportunity used. The rates fit to any-touchdown Brier, with players omitted when exact prior rows or earlier positional support are missing.

| 2026 holdout | n | Scored at least once | Overall Brier | Location-only Brier | Pooled location-share Brier |
| --- | ---: | ---: | ---: | ---: | ---: |
| Rushing | 434 | 120 | .17849 | .18991 | .18341 |
| Receiving | 678 | 152 | .16810 | .17320 | .16805 |

A raw location split worsened event accuracy in both channels. Location-share shrinkage reduced the damage, and the apparent receiving change was .00004 with slightly worse count MAE. No conversion change promoted. Continue actual forecasted high-value touches, game context and prospectively frozen appropriate touchdown markets. A historical zero is recognized only on verified records. This is conditional played/opportunity support and does not prove live tournament performance.

## Use and remaining work

Run `nba_tracking_capture.py --output <directory>` for yesterday ET or pass explicit dates. Run `nba_tracking_role_replay.py` with verified schedule and archived true game boxes. Run `nfl_td_location_replay.py <NFL_Play_Opportunity_Raw_Nov29.zip> --output <report.json>`. Files and source hashes live in the private [development receipt](https://github.com/JakeRobes24/dfs-model-2-history/blob/main/project-control/2026-12-01-nba-tracking-nfl-td-location.md). Keep NBA injury/usage and chance forecasting, NFL routes and opportunity, sources and markets, simulation, lineup/portfolio alternatives, personal challenger and post-slate learning in the rolling queue. Hosted account recovery, complete final availability and lock receipts remain RC1 requirements. No production release or MLB work.
