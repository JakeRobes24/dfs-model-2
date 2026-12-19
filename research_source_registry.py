"""Persistent research checklist, distinct from numerical source acceptance.

The saved project index and rolling readiness plan are the source of this registry.
An implemented adapter is not proof of current slate coverage.
"""
import json
import re

import pandas as pd

from evidence import publication_times

# name, NBA integration, NFL integration, research purpose
SOURCES = (
    ('Official NBA reports / NBA Stats','Automatic','Not applicable','Dated availability, official boxes and rotations. The pre-tip watch checks exact games for explicit starter fives. Historical Stats tracking and NBA Inside the Game/AWS/Hawk-Eye share league provenance. Exact-date passing and hustle are audited separately.'),
    ('Official NFL reports / statistics','Not applicable','Manual required','Exact game-day inactive articles can be reviewed with publication and retrieval times. Confirm actives separately. Official workload and results support historical review.'),
    ('RotoWire','Automatic','Manual research','Minutes, lineups and roles. Optional recent player-news RSS in both sports has partial coverage. Public NFL recaps provide dated historical snaps and route counts. Verify against final schedules and box counts.'),
    ('Bleacher Report','Public editorial RSS','Public editorial RSS','Dated front-page articles and exact-name review leads. Verify player status with the league or team. Mobile push remains manual.'),
    ('Sleeper','Public advisory API','Public advisory API','Keyless noncommercial player map and roster-add trends. Cache full maps daily and use exact-name/team leads for review. Game-day availability requires separate evidence.'),
    ('NBA House','Automatic minutes adapter under access review','Not applicable','Public player pages show dated tracking, including potential assists, rebound chances, touches and deflections. Current terms prohibit bulk copying and automated scraping. Tracking is a manual reference pending permission or an authorized feed; reconcile individual observations to exact boxes.'),
    ('RotoGrinders','Automatic','Manual required','Platform-specific projections and opportunity; public sample only, full board subscription required'),
    ('Courtside','Manual research','Not applicable','Morning historical minutes/stat reference only; no injury, rest, starter or late trade updates; do not count as live consensus without verification'),
    ('PropSims','Automatic','Public weekly reference','NBA paired points and minutes. NFL Sunday afternoon market-informed FanDuel median and 85th percentile with exact contest and schedule checks'),
    ('Edgehalla','Public minutes and rate reference','Not applicable','Conditional minutes and box-score estimates derived from historical season and recent player logs. Publication time unverified'),
    ('Drop Coverage','Public timed component preview','Not applicable','Dated NBA minutes and scoring components for the public preview game. Verify player IDs, lineup status and outcomes before weighting'),
    ('Daily Fantasy Fuel','Automatic','Public FanDuel classic and single-game references','Platform-specific fantasy projections. Exact board, dates, identity, salary, publication and reviewed provenance required. Public board does not expose projected minutes.'),
    ('LineupExperts','Reference + verified upload','Manual required','Public projected stat lines; verified timestamp required for numerical use; licensed API documented'),
    ('Fantasy Team Advisors','Reference + optional archive','Manual research','Points, minutes, ownership, ceiling and teammate-absence splits; limited public preview'),
    ('FantasySportsEdge','Reference','Manual research','Dated FanDuel points including lower salaries; aggregates multiple undisclosed sources; reference only'),
    ('DraftEdge','Manual research','Manual research','Projection and lineup comparison; public board masks projections and does not show paired minutes; authorized feed unverified'),
    ('RotoQL / stat-api','Manual research','Manual research','Projections, ownership; STAT-API documents paired NBA minutes and full stat lines with input timestamp; API key and access tier required; count shared provenance once'),
    ('Linemate','Manual research','Manual research','App-based player trends and matchup checks; no verified public projection feed'),
    ('WalterPicks','Manual research','Manual research','App-based player projections and matchup validation; no verified public dated feed'),
    ('MatchWiz','Reference','Not established','Dated lineup minutes and partial PTS/REB/AST; FanDuel optimizer board separately available but exact current slate and timestamp unverified; provenance unverified'),
    ('TheCapper','Manual research','Not established','Dated conditional minutes and partial box-score projections; public table omits blocks; assumes player plays; exact slate date required; independent provenance unverified'),
    ('KeelStats','Reference','Not established','Public dated Tonight minutes and historical L10/starts/usage; returning players omitted from redistribution; reference only'),
    ('FantasyProjections','Identity unresolved','Identity unresolved','Confirm exact provider before numerical use'),
    ('The Fantasy Footballers','Not applicable','Manual required','Weekly roles, matchup, injury and DFS research'),
    ('Fantasy Points','Not established','Manual research','Weekly projections, XFP, routes, first-read share, teammate splits and efficiency. Data Suite requires sign-in; use free public newsletter/articles as one source family, research only; no automatic scoring vote'),
    ('4for4','Not applicable','Public weekly reference','Dated FanDuel points and components, including defense points allowed, sacks and turnovers. Verify matchup and cutoff. Full board requires authorized subscription access'),
    ('FantasySharks','Not applicable','Manual research','Weekly platform-specific projections'),
    ('Upper Hand Fantasy','Not applicable','Manual required','Workload, role and matchup analysis'),
    ('FF Today','Not applicable','Public research candidate','Weekly offensive stat projections. Verify publication time and FanDuel scoring before exact slate comparison'),
    ('DailyFantasy.tips','Not applicable','Public research candidate','Platform-specific points, salary and provider IDs. Blends two unnamed sources. Require timezone and exact contest verification'),
    ('DFS Studio','Manual dated preview reference','Public single-game reference','Dated FanDuel preview tables. Report limited coverage and verify original contest, pre-tip timing, forecast basis and lineage before any numerical review. Postgame pages are ineligible.'),
    ('Footballguys','Not applicable','Public weekly FanDuel reference','Public preview shows weekly projections and Classic salaries. Verify compatible exact salaries, the observation window, roles and provenance. The accessible preview has limited coverage.'),
    ('FTN via nflverse','Not applicable','Historical research','Play charting. Primary-read field failed the 2026 exact-target audit; validate coding before using first-read rates'),
    ('nflverse public data releases','Not applicable','Historical research','Schedule, weekly roster identity, counting stats, snaps and passing pressure. Week 12 retrospective single-game roster matched 45 of 50 contest IDs by unique name, team and position. Verify freshness and official game-day status separately; retain one source family'),
    ('PBP Stats','Historical research','Not applicable','Possession and usage data with partial historical game coverage. Verify official schedule and complete prior team games'),
    ('Fantasy Life Utilization','Not applicable','Manual research candidate','Historical snaps, routes, targets and red-zone opportunities. Game log subscription gate; verify authorized dated exports before use'),
    ('ffopportunity / ffverse','Not applicable','Historical research candidate','2025 and 2026 weekly opportunities verified. NFL model-derived fantasy components require exact volume and yardage matching. Historical source with unverified publication lag'),
    ('SportsDataIO','API access unverified','API access unverified','Documented player projection feeds; NBA minutes and platform scoring. No authorized numerical coverage established'),
    ('SpreadModel','Access unverified','Access unverified','Advertised player stat-line and platform projections; direct documentation returned 502. Require verified data and timestamp'),
    ('PFF Usage and Production','Not applicable','Manual research candidate','Documented snap, route, target and situational usage fields; player-level access and dated export not established'),
    ('Fantasy Six Pack','Not applicable','Access unverified','Advertised usage table; direct access returned 403. Route statistics attributed to Fantasy Life, not an independent vote'),
    ('FantasyPros','API access unverified','API access unverified','Documented projection endpoints require API key; verify scoring, dates and underlying expert overlap before comparisons'),
    ('SumerSports','Not applicable','Public historical and matchup reference','Public season-to-date QB/RB/WR/TE and team efficiency, routes, target share and rushing opportunity. Situational splits partly subscription-gated; verify dated game-level data and exact identities before historical replay. Third-party fantasy consensus is not an independent forecast vote'),
    ('BankrollSZN','Public historical tracking candidate','Not established','Public recent potential-assist and conversion table; DFS sample defaults to DraftKings, full board requires free account. Verify dated game logs, FanDuel tab, exact slate and provenance; no independent forecast vote'),
    ('Statyx','Public tracking candidate','Not established','Advertised historical opportunity, shooting, usage and teammate splits with CSV; inspected page had no numerical board rows. Verify export and identity before modeling'),
    ('StatRankings','Limited public projection candidate','Public historical usage candidate','NBA Nov27 and Nov30 public preview displayed three DraftKings point rows; Nov30 board reported last loaded results, expanded stat/minutes access unverified; no FD rate. NFL dated first-read leaderboard and recent summaries; verify denominator, raw counts, upstream charting and game-level dates before using first-read rates'),
    ('HeatRadar','Not established','Public routes candidate','Charted routes claimed; route participation denominator is maximum charted team pass-play count, not independently verified team dropbacks. Numerical table empty on direct recheck; verify exact weekly exports and charting lineage'),
    ('Vektor Labs','Public historical minutes candidate','Not established','Dated conditional minutes, points/rebounds/assists/threes and separate availability. One recovered historical game matched; freeze time and probability censoring require verification. No full FD projection or automatic vote.'),
    ('Parlae','Public numerical candidate','Not established','Displayed dated minutes, FD-equivalent scoring and component ranges. Direct board returned previous date despite current search snippet. Verify exact date, point semantics, publication time and upstream independence.'),
    ('Volt Fantasy','Not established','Public weekly component candidate','Week 12 half-PPR, projected carries/targets, catches, yards and ranges; relative update time and game freeze claim require independent capture. No FD bonus/turnover equivalence assumed.'),
    ('Malter Analytics','Not established','Public weekly component candidate','Dated weekly half-PPR, projected stat lines and trailing-three-game snap, target and carry shares. Historical shares are not projected opportunities; exact game and source timing required.'),
    ('Dimers','Limited public component candidate','Limited public component candidate','Dated stat projections; most numerical rows locked, full board/CSV access not verified. Do not infer minutes or FD scoring; no subscription or automatic vote.'),
    ('TipoffLab','Public dated minutes candidate','Not established','Selected historical minutes and injury redistribution estimates; Nov27 16 matched minutes rows including eight FanDuel salaries below 5000. DraftKings scoring, no FD conversion; private beta full board and source lineage unverified. No automatic vote.'),
    ('Statz','Limited public component candidate','Not established','Public sample of points, rebounds, assists, threes, steals and blocks with ranges; minutes and turnovers not exposed in inspected board. Broader access requires account; no full FD rate or automatic vote.'),
    ('Huffalytics','Not established','Public weekly component candidate','Public weekly PPR depth-player receiving projections including receptions and yards. Publication time and upstream provenance unverified; ambiguous Rush/Touches/TD fields are not inferred as attempts, targets or channel-specific touchdowns. No automatic vote.'),
    ('Fantasy Football Gameplan','Not applicable','Public historical usage candidate','Week 11 target counts and rounded shares matched ten selected nflverse archive records. Shared nflverse/FTN lineage, not independent forecast evidence. Mixed week 11/12 page sections require scope checks; no snap or all-route counts.'),
    ('hoopR / SportsDataverse','Historical acquisition','Not applicable','Digest-pinned ESPN boxes and schedules plus published ESPN and NBA Stats shot-location archives. Exact game and player crosswalks required; court locations do not contain defender distance or optical metrics. Treat republished counts as the same upstream lineage.'),
    ('SlateSims','Not applicable','Public historical usage candidate','Public aggregate usage leaders; advanced views may require free email. Routes reconstructed from on-field dropbacks, not charted routes. Shared nflverse/ffopportunity provenance; no independent projection vote.'),
    ('NFL Data Warehouse','Not applicable','Public historical usage candidate','Advertised weekly game-log and CSV export with opportunities and efficiency; inspected response contains no numeric player table. Supplied input lineage and expected-point scoring unverified. No automatic vote.'),
    ('Statsbench','Not applicable','Public postgame snap-count candidate','Week 12 offensive snaps and rounded shares matched 25 spot checks against NFL gamebooks and an official club snap report. Retrieve and save the dated opponent/week section; upstream lineage and release lag unverified. Postgame research only, no projection or independent vote.'),
    ('NFL Next Gen Stats','Not applicable','Historical research','Verified automated weekly tracking acquisition: 839 passing, 850 rushing and 1876 receiving matched observations across 2025 and 2026 through week 11 (December 1 capture). Minimum opportunity thresholds censor coverage. Same NFL tracking lineage via nflverse; no automatic scoring vote. Verify publication lag before prospective use.'),
    ('Dunks & Threes','Public impact and rate reference','Not applicable','December 1 public expected EPM table displayed minutes, usage and per-100 statistical rates. Archive dates can reflect refitted models. Dated export access and independence from common NBA inputs are unverified. No projection vote.'),
    ('Basketball-Reference BPM','Public impact reference','Not applicable','Documented box-score rate, in impact points per 100 possessions. Underlying counting data are overlapping, and this is not a minutes, opportunities or fantasy-points forecast.'),
    ('StatSplits','Public postgame basic box candidate','Not applicable','Nov. 30 game-level basic production and minutes supported 115 exact contest joins over six final games. The inspected table has rounded minutes and omits steals, blocks and turnovers. Derived splits and input availability need verification before any pregame use.'),
    ('Stat Pick','Manual research candidate','Manual research candidate','Previously reviewed public matchup, defense-vs-position and weekly role/rankings reference. Free player limits and access terms apply; no authorized bulk feed established. Verify current date, FanDuel scoring components, exact player scope and independent lineage; no automatic projection vote.'),
    ('FF Wrapped','Not applicable','Manual historical workload candidate','Public NFL Spotlight and recent opportunities support role investigation. Player comparison projections and recent stats use Sleeper lineage; not an independent projection vote. Historical PPR expected points are not a prospective FanDuel forecast. Verify dates and role with official evidence.'),
    ('FanDuel Research / numberFire','Manual baseline-lineage review','Manual baseline-lineage review','Potential shared DAILY baseline projection lineage; historical numberFire engine attribution documented. Current upstream version and exact DAILY provenance unverified. Never count the brands as independent corroboration; separately evaluate editorial or raw-stat evidence.'),
)
# Verified public access paths; links are not evidence of current coverage.
# Recovered historical reference paths are not proof of present-day availability.
HISTORICAL_RESEARCH_LINKS = {
    'Fantasy Points': 'https://fantasypointsdata.com/',
    'Dunks & Threes': 'https://dunksandthrees.com/epm',
    'Basketball-Reference BPM': 'https://www.basketball-reference.com/about/bpm2.html',
    'NFL Next Gen Stats': 'https://nflreadr.nflverse.com/reference/load_nextgen_stats.html',
    'StatSplits': 'https://statsplits.com/en/nba/results',
    'Statsbench': 'https://blog.statsbench.com/nfl-snap-counts/',
    'Fantasy Football Gameplan': 'https://fantasygameplan.com/usage',
    'hoopR / SportsDataverse': 'https://hoopr.sportsdataverse.org/articles/getting-started-hoopR.html',
    'SlateSims': 'https://slatesims.com/nfl.html',
    'NFL Data Warehouse': 'https://nfl-data-warehouse.pages.dev/',
    'MatchWiz': 'https://matchwiz.ai/nba/lineups',
    'TheCapper': 'https://thecapper.io/nba/projections/',
    'KeelStats': 'https://keelstats.com/nba/usage',
}
RESEARCH_LINKS = {
    'Bleacher Report': 'https://apps.apple.com/us/app/bleacher-report-sports-news/id418075935',
    'Stat Pick': 'https://www.statpick.ai/',
    'FF Wrapped': 'https://ffwrapped.com/nfl-spotlight',
    'FanDuel Research / numberFire': 'https://www.fanduel.com/research/nba/fantasy/dfs-projections',
    'Sleeper': 'https://docs.sleeper.com/',
    'Fantasy Points': 'https://newsletter.fantasypoints.com/',
    'Huffalytics': 'https://huffalytics.com/nfl/w/12/',
    'TipoffLab': 'https://dfs.tipofflab.com/nba-dfs-projections/2026-11-27',
    'Statz': 'https://statz.ai/nba/projections/players',
    'Vektor Labs': 'https://www.vektorlabs.app/nba',
    'Parlae': 'https://parlae.io/fantasy/nba/projections',
    'Volt Fantasy': 'https://voltfantasy.com/nfl/projections',
    'Malter Analytics': 'https://www.malteranalytics.com/fantasy-football',
    'Dimers': 'https://www.dimers.com/nba/player-projections',
    'BankrollSZN': 'https://bankrollszn.com/nba-assist-luck',
    'Statyx': 'https://statyx.io/nba-props/data-lab',
    'StatRankings': 'https://statrankings.com/nfl/advanced/players/usage/first-read-target-share',
    'HeatRadar': 'https://heatradar.app/nfl/routes',
    'SumerSports': 'https://sumersports.com/players/wide-receiver/',
    'MatchWiz': 'https://matchwiz.ai/nba/lineups',
    'TheCapper': 'https://thecapper.io/nba/projections/',
    'KeelStats': 'https://keelstats.com/nba/usage',
    'LineupExperts': 'https://www.lineupexperts.com/basketball/projections?flt_pos=Utility&flt_proj_time_period=Today',
    'Fantasy Team Advisors': 'https://fantasyteamadvisors.com/guides/nba-usage-bump/',
    'FantasySportsEdge': 'https://fantasysportsedge.com/nba/projections',
    'DraftEdge': 'https://draftedge.com/nba/nba-daily-projections/',
    'RotoQL / stat-api': 'https://stat-api.com/docs/data-dictionary/nba/',
    'Linemate': 'https://linemate.io/',
    'WalterPicks': 'https://www.walterpicks.com/',
    'Courtside': 'https://courtside.higgsfield.app/projections',
    '4for4': 'https://www.4for4.com/dfs-legacy-generators',
    'Edgehalla': 'https://www.edgehalla.com/fantasy-basketball/projections/today/minutes',
    'Drop Coverage': 'https://thedropcoverage.com/api',
    'PropSims': 'https://propsims.com/nba/dfs/',
    'FF Today': 'https://www.fftoday.com/rankings/',
    'DailyFantasy.tips': 'https://dailyfantasy.tips/nfl/',
    'DFS Studio': 'https://dfs.studio/projections/fanduel/nfl/',
    'Footballguys': 'https://www.footballguys.com/projections/duration/fanduel',
    'FTN via nflverse': 'https://nflreadr.nflverse.com/reference/load_ftn_charting.html',
    'nflverse public data releases': 'https://github.com/nflverse/nflverse-data/releases',
    'PBP Stats': 'https://api.pbpstats.com/docs',
    'Fantasy Life Utilization': 'https://www.fantasylife.com/nfl/utilization-report/game-log',
    'ffopportunity / ffverse': 'https://ffopportunity.ffverse.com/',
    'SportsDataIO': 'https://sportsdata.io/developers/workflow-guide/nba',
    'PFF Usage and Production': 'https://www.pff.com/news/fantasy-football-usage-production-report',
    'FantasyPros': 'https://api.fantasypros.com/public/v2/docs',
}
NBA_RETRIEVAL_MINUTES_BOARDS = ('MatchWiz', 'Edgehalla', 'Drop Coverage')
NBA_MINUTES_REFERENCE_BOARDS = (*NBA_RETRIEVAL_MINUTES_BOARDS, 'KeelStats')
NBA_REFERENCE_BOARDS = ('LineupExperts', 'FantasySportsEdge', 'Fantasy Team Advisors',
                        *NBA_MINUTES_REFERENCE_BOARDS)

AUTOMATIC_NBA = {
    'Official NBA reports / NBA Stats': ('NBA injury report','NBA recent box scores'),
    'RotoWire': ('RotoWire starters and minutes',),
    'NBA House': ('NBA House projected minutes',),
    'RotoGrinders': ('RotoGrinders',),
    'PropSims': ('PropSims',),
    'Daily Fantasy Fuel': ('Daily Fantasy Fuel',),
    'Bleacher Report': ('Bleacher Report',),
    'Sleeper': ('Sleeper',),
}

NBA_FORECAST_PROVIDERS = {
    'daily-fantasy-fuel': 'Daily Fantasy Fuel',
    'lineupexperts': 'LineupExperts',
    'nba-house': 'NBA House',
    'propsims': 'PropSims',
    'rotogrinders': 'RotoGrinders',
    'rotowire': 'RotoWire',
}

def registry_receipt(sport, cutoff, automatic_status, reference_status, manual=(), *,
                     replay=False, contest_ids=None, eligible_ids=None, coverage=None):
    """Inventory all registered routes with optional exact-pool matched coverage.

    A route audit does not certify scoring admission. A source can be inspected,
    historical, or inaccessible while still lacking an exact-slate capture.
    Coverage maps sources to metric names and sets of matched contest IDs.
    """
    if sport not in ('NBA', 'NFL'):
        raise ValueError('Registry currently covers NBA and NFL.')
    cutoff = pd.Timestamp(cutoff)
    if pd.isna(cutoff) or cutoff.tzinfo is None:
        raise ValueError('Registry cutoff must be timezone aware')
    names = {r[0] for r in SOURCES}
    reports = {}
    for row in manual:
        name = row.get('source')
        if name not in names or name in reports:
            raise ValueError('Unknown or duplicate registry review')
        when = publication_times(pd.Series([row.get('reviewed_at')])).iloc[0]
        if (pd.isna(when) or when > cutoff
                or when.tz_convert('America/New_York').date() != cutoff.tz_convert('America/New_York').date()
                or not re.fullmatch(r'[a-f0-9]{64}', str(row.get('evidence_sha256','')))
                or row.get('status') not in {'reviewed/advisory','used','stale','inaccessible','historical-only','not applicable'}
                or not str(row.get('evidence','')).strip()):
            raise ValueError('Invalid source review receipt')
        reports[name] = row

    original_ids = tuple(contest_ids) if contest_ids is not None else None
    full = set(original_ids) if original_ids is not None else None
    eligible = set(eligible_ids) if eligible_ids is not None else None
    if full is not None and (not full or len(full) != len(original_ids)
            or not all(isinstance(pid, str) and re.fullmatch(r'\d+-\d+', pid) for pid in full)
            or len({pid.split('-')[0] for pid in full}) != 1):
        raise ValueError('Source coverage requires distinct IDs from one contest')
    if ((eligible is not None and (full is None or not eligible <= full))
            or (coverage is not None and (full is None or not set(coverage) <= names))):
        raise ValueError('Source coverage requires an exact contest scope')
    metric_ids = {
        source: {metric: set(ids) for metric, ids in metrics.items()}
        for source, metrics in (coverage or {}).items()
    }
    if any(not ids <= full for metrics in metric_ids.values() for ids in metrics.values()):
        raise ValueError('Source coverage contains a player outside the contest')

    statuses = dict(automatic_status)
    aliases = {'NBA injury report':('NBA official injury report',),
               'RotoWire starters and minutes':('RotoWire lineups and minutes','RotoWire confirmed starters and minutes')}
    rows = []
    for name, nba, nfl, purpose in SOURCES:
        mode = nba if sport == 'NBA' else nfl
        status, detail, route = 'not yet checked', 'No verified current review', 'manual / authorized source review'
        if mode in ('Not applicable', 'Not established'):
            status = 'not applicable' if mode == 'Not applicable' else 'not established'
            detail, route = mode, 'none'
        elif name in reports:
            status, detail, route = reports[name]['status'], reports[name]['evidence'], 'operator receipt'
        if sport == 'NBA' and mode not in ('Not applicable', 'Not established'):
            values = []
            for label in AUTOMATIC_NBA.get(name, ()):
                value = next((statuses[key] for key in (label, *aliases.get(label, ())) if key in statuses), None)
                if value is not None:
                    values.append(str(value))
            if values:
                observed = ' | '.join(values)
                if name in reports:
                    detail += ' | Automatic: ' + observed
                else:
                    route, detail = 'automatic capture', observed
                    status = ('inaccessible' if all(v.lower().startswith('unavailable') for v in values)
                              else 'captured / attempted; scoring not certified')
        if name in reference_status and (sport == 'NBA' or full is not None) and mode not in ('Not applicable', 'Not established'):
            observed = str(reference_status[name])
            if name in reports:
                detail += ' | Reference: ' + observed
            else:
                route, detail = 'reference capture', observed
                status = 'inaccessible' if 'unavailable' in detail.lower() else 'reviewed/advisory'
        result = dict(source=name, sport=sport, integration=mode, status=status,
                      route=route, evidence=detail, replay=replay)
        if full is not None:
            reviewed = reports.get(name, {})
            counts = {
                metric: {'matched_ids': len(ids),
                         'eligible_matched_ids': len(ids & eligible) if eligible is not None else None}
                for metric, ids in metric_ids.get(name, {}).items()
            }
            result.update(cutoff_utc=cutoff.tz_convert('UTC').isoformat(), contest_ids=len(full),
                          eligible_ids=len(eligible) if eligible is not None else None,
                          reviewed_at=reviewed.get('reviewed_at'),
                          evidence_sha256=reviewed.get('evidence_sha256'),
                          matched_coverage_json=json.dumps(counts, sort_keys=True))
        rows.append(result)
    return pd.DataFrame(rows)


def unreviewed_applicable(receipt):
    return sorted(receipt.loc[receipt.status.eq('not yet checked'), 'source'].tolist())


def research_checklist(sport, source_status=()):
    """Every saved source remains visible; unattempted sources never look checked."""
    if sport not in ('NBA','NFL'):
        raise ValueError('Registry currently covers NBA and NFL; MLB inventory is unfinished.')
    status = dict(source_status)
    rows = []
    for name,nba,nfl,purpose in SOURCES:
        mode = nba if sport == 'NBA' else nfl
        if mode in ('Not applicable','Not established'):
            continue
        labels = AUTOMATIC_NBA.get(name,()) if sport == 'NBA' else ()
        if labels:
            current = ' | '.join(f'{label}: {status.get(label,"Not checked this refresh")}' for label in labels)
        elif sport == 'NBA' and name in NBA_REFERENCE_BOARDS and name in status:
            current = status[name]
        elif mode == 'Identity unresolved':
            current = 'Identity not verified'
        else:
            current = 'Not verified by automatic refresh; use applicable reference or manual check'
        link = {('NFL', 'PropSims'): 'https://propsims.com/dfs/fanduel/',
                ('NFL', 'Dimers'): 'https://www.dimers.com/nfl/player-projections',
                ('NFL', 'FanDuel Research / numberFire'): 'https://www.fanduel.com/research/nfl/fantasy/dfs-projections',
                ('NFL', 'Stat Pick'): 'https://www.statpick.ai/start-sit',
                ('NBA', 'Stat Pick'): 'https://www.statpick.ai/nba/defense-vs-position' }.get((sport, name), RESEARCH_LINKS.get(name, ''))
        rows.append({'Source':name,'Integration':mode,'Research purpose':purpose,'Refresh evidence':current,
                     'Verified access link': link,
                     'Historical reference link': HISTORICAL_RESEARCH_LINKS.get(name, '')})
    return pd.DataFrame(rows,columns=['Source','Integration','Research purpose','Refresh evidence','Verified access link','Historical reference link'])


def predictive_coverage(sport, *, matched=None, captured=None):
    """Label records in the selected archive independently of provider accessibility.

    Matched counts use (provider, metric) because one player can contribute to
    multiple metrics. Captured counts describe forecast rows awaiting outcomes.
    """
    matched = matched or {}
    captured = captured or {}
    checklist = research_checklist(sport)[['Source', 'Integration']]
    aliases = NBA_FORECAST_PROVIDERS if sport == 'NBA' else {}
    metrics = {}
    for (provider, metric), count in matched.items():
        if count > 0:
            metrics.setdefault(aliases.get(provider, provider), []).append(f'{metric} ({count})')
    checklist['Matched forecast rows by metric'] = checklist.Source.map(
        lambda source: ', '.join(sorted(metrics.get(source, ()))))
    checklist['Forecast rows awaiting outcomes'] = checklist.Source.map(captured).fillna(0).astype(int)
    return checklist.assign(Evidence=checklist.apply(
        lambda row: 'Matched outcomes' if row['Matched forecast rows by metric'] else
        'Captured forecasts' if row['Forecast rows awaiting outcomes'] else 'No comparable rows in this archive',
        axis=1))


# Highest established use across sports, not a live coverage or deployment claim.
# A source may have a lower integration level in the other sport.
MODEL_SUPPORT = {
    'Official NBA reports / NBA Stats': 'NBA: official availability and historical rotation/production',
    'Official NFL reports / statistics': 'NFL: manual official status and outcome evidence',
    'RotoWire': 'NBA: starter and minutes evidence; NFL: manual research',
    'NBA House': 'NBA: minutes evidence',
    'RotoGrinders': 'NBA: minutes and point consensus; NFL: manual research',
    'PropSims': 'NBA: minutes and point consensus; NFL: advisory weekly reference',
    'Daily Fantasy Fuel': 'NBA: point consensus; NFL: reviewed FanDuel projection evidence',
    'LineupExperts': 'NBA: conditional verified points upload; automatic public board is reference only',
}
INTEGRATED_REFERENCE = {
    'Fantasy Team Advisors', 'FantasySportsEdge', 'MatchWiz', 'KeelStats',
    'Edgehalla', '4for4', 'DailyFantasy.tips', 'DFS Studio', 'Footballguys',
}
MANUAL_HISTORICAL = {
    'Courtside', 'Drop Coverage', 'DraftEdge', 'RotoQL / stat-api',
    'Linemate', 'WalterPicks', 'TheCapper', 'The Fantasy Footballers',
    'Fantasy Points', 'FantasySharks', 'Upper Hand Fantasy', 'FTN via nflverse', 'nflverse public data releases',
    'PBP Stats', 'SumerSports', 'NFL Next Gen Stats',
    'Stat Pick', 'FF Wrapped', 'FanDuel Research / numberFire',
}
NBA_POINT_FAMILIES = {'Daily Fantasy Fuel', 'PropSims', 'RotoGrinders', 'LineupExperts'}
NBA_MINUTE_PROVIDERS = {'RotoWire', 'NBA House', 'PropSims', 'RotoGrinders'}


def source_inventory():
    """All registered providers, one row each; no inference of live acceptance.

    New names default to candidate pending explicit classification. NFL has no
    automatic weighted independent point consensus in the reviewed staging path.
    Separate the base contest and DAILY inputs from external research providers.
    """
    names = [r[0] for r in SOURCES]
    groups = [set(MODEL_SUPPORT), INTEGRATED_REFERENCE, MANUAL_HISTORICAL]
    if len(names) != len(set(names)) or any(
            not g <= set(names) for g in groups) or any(
            a & b for i,a in enumerate(groups) for b in groups[i+1:]):
        raise ValueError('Source inventory has duplicate or stale classifications')
    rows = []
    for name,nba,nfl,purpose in SOURCES:
        if name in MODEL_SUPPORT:
            tier = 'Direct or conditional model support'
        elif name in INTEGRATED_REFERENCE:
            tier = 'Integrated advisory reference'
        elif name in MANUAL_HISTORICAL:
            tier = 'Manual or historical research'
        else:
            tier = 'Candidate / further verification'
        rows.append({'Source':name, 'Highest established use':tier,
                     'NBA integration':nba, 'NFL integration':nfl,
                     'NBA eligible point family':name in NBA_POINT_FAMILIES,
                     'NBA eligible automatic minutes provider':name in NBA_MINUTE_PROVIDERS,
                     'NFL automatic point consensus':False,
                     'Model contribution':MODEL_SUPPORT.get(name, 'Research only; no automatic scoring vote'),
                     'Research purpose':purpose,
                     'Verified access link':RESEARCH_LINKS.get(name,'')})
    return pd.DataFrame(rows)


def source_inventory_counts():
    """Counts of registry entries, not the number of successfully fetched sources."""
    return source_inventory()['Highest established use'].value_counts().to_dict()
