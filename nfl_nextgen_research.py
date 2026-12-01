"""Schedule- and count-matched Next Gen Stats historical efficiency benchmark.

Same NFL tracking lineage through nflverse. Weekly observations only; missing
threshold-censored rows are never zero. No live fantasy points or weights.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import mean
import re
from urllib.error import HTTPError
from uuid import uuid4

import nfl_public_weekly_research as base
from nfl_snap_pressure_research import calendar, records

LIMITS = {2025: 18, 2026: 11}
SPECS = {
    'passing': ('attempts', 'completions', 'expected_completion_percentage'),
    'rushing': ('rush_attempts', 'rush_yards', 'expected_rush_yards'),
    'receiving': ('targets', 'yards', 'avg_expected_yac'),
}
GRID = (0., .25, .5, .75, 1.)
ASSETS = {kind: f'nextgen_stats/ngs_{kind}.csv' for kind in SPECS}
ASSETS.update({f'player_{y}': f'stats_player/stats_player_week_{y}.csv' for y in LIMITS})
ASSETS['schedule'] = 'schedules/games.csv'


def download(name):
    url = base.BASE + ASSETS[name]
    try:
        return base._download_asset(url, url)
    except HTTPError as exc:
        if exc.code != 618 or 'jwt:expired' not in str(exc.reason).lower():
            raise
        exc.close()
        return base._download_asset(url, f'{url}?dfs_refresh={uuid4().hex}')


def stat_rows(raw, year, games):
    fields = ('game_id','season','week','season_type','team','opponent_team',
              'player_id','position','attempts','completions','carries','rushing_yards',
              'targets','receptions','receiving_yards')
    result = {}
    for r in records(raw, fields):
        if r['season'] != str(year) or r['season_type'] != 'REG':
            continue
        w = int(r['week'])
        if not 1 <= w <= LIMITS[year]:
            continue
        g,t,o,p = (r[k] for k in ('game_id','team','opponent_team','player_id'))
        if not re.fullmatch(r'00-\d+',p or '') or games.get(g) not in ((year,w,t,o),(year,w,o,t)):
            continue
        key = (year,w,t,p)
        if key in result:
            raise ValueError('Duplicate counting-stat identity')
        result[key] = dict(game=g, position=r['position'],
                           **{k:base.num(r[k],integer=True,nonnegative=k not in ('rushing_yards','receiving_yards')) for k in fields[8:]})
    return result


def matched_rows(raw, kind, stats):
    volume, outcome, expectation = SPECS[kind]
    required = {'season','week','season_type','team_abbr','player_gsis_id',volume,outcome,expectation}
    if kind == 'receiving':
        required.update(('receptions','avg_yac'))
    raw_rows = records(raw, required)
    grouped = defaultdict(list)
    skipped = Counter()
    for r in raw_rows:
        y,w = int(r['season']),int(r['week'])
        if y not in LIMITS or r['season_type'] != 'REG' or not 1 <= w <= LIMITS[y]:
            skipped['outside_week_scope'] += 1
            continue
        key = (y,w,r['team_abbr'],r['player_gsis_id'])
        grouped[key].append(r)
    result = {}
    for key, versions in grouped.items():
        if len(versions) != 1:
            skipped['ambiguous_ngs_identity'] += len(versions)
            continue
        r = versions[0]
        official = stats.get(key)
        if official is None:
            skipped['unmatched_weekly_identity'] += 1
            continue
        try:
            n = base.num(r[volume],integer=True,nonnegative=True)
            actual = base.num(r[outcome],integer=True)
            expected = base.num(r[expectation])
            if n is None or n <= 0 or actual is None or expected is None:
                raise ValueError('Incomplete or nonpositive volume')
            if kind == 'passing':
                if (official['position'] != 'QB' or (n,actual) != (official['attempts'],official['completions'])
                        or not 0 <= actual <= n or not 0 <= expected <= 100):
                    raise ValueError('Passing count mismatch')
                expected = n*expected/100
            elif kind == 'rushing':
                if (official['position'] != 'RB' or (n,actual) != (official['carries'],official['rushing_yards'])
                        or not 0 <= expected <= 400):
                    raise ValueError('Rushing count mismatch')
            else:
                rec = base.num(r['receptions'],integer=True,nonnegative=True)
                yac = base.num(r['avg_yac'])
                if (official['position'] not in ('RB','WR','TE')
                        or (n,actual,rec) != (official['targets'],official['receiving_yards'],official['receptions'])
                        or rec is None or not 0 < rec <= n or yac is None or not 0 <= expected <= 50
                        or not -20 <= yac <= 100):
                    raise ValueError('Receiving count mismatch')
                # Replace only the historical observed YAC component with expected YAC.
                # This is a retrospective rate reference, not a new target forecast.
                expected = actual + rec*(expected-yac)
            result[key] = dict(game=official['game'],position=official['position'],n=n,actual=actual,expected=expected)
        except (TypeError,ValueError):
            skipped['incomplete_or_count_mismatch'] += 1
    return result, dict(skipped)


def build_pairs(rows, teams):
    pairs = []
    skip = Counter()
    for (y,w,t,p), current in sorted(rows.items()):
        prior = sorted(k for k in teams.get((y,t),{}) if k < w)[-4:]
        if len(prior) != 4:
            skip['short_schedule'] += 1
            continue
        history = [rows.get((y,k,t,p)) for k in prior]
        if any(h is None or h['position'] != current['position'] for h in history):
            skip['missing_or_changed_prior_role'] += 1
            continue
        volume = sum(h['n'] for h in history)
        if volume <= 0:
            skip['no_prior_volume'] += 1
            continue
        pairs.append(dict(year=y,week=w,team=t,id=p,game=current['game'],position=current['position'],
                          history_weeks=prior,forecast_volume=volume/4,
                          baseline_rate=sum(h['actual'] for h in history)/volume,
                          ngs_rate=sum(h['expected'] for h in history)/volume,
                          actual=current['actual'],actual_volume=current['n']))
    return pairs,dict(skip)


def evaluate(rows):
    train=[r for r in rows if r['year']==2025]
    holdout=[r for r in rows if r['year']==2026]
    def prediction(r,w):
        return r['forecast_volume']*((1-w)*r['baseline_rate']+w*r['ngs_rate'])
    def loss(group,w):
        return mean(abs(r['actual']-prediction(r,w)) for r in group)
    if len(train)<50 or len(holdout)<25:
        return dict(status='insufficient_support',train_n=len(train),holdout_n=len(holdout))
    fit=min(GRID,key=lambda w:(loss(train,w),w))
    def summary(group):
        return dict(n=len(group),players=len({r['id'] for r in group}),
                    baseline_mae=loss(group,0),candidate_mae=loss(group,fit),
                    volume_mae=mean(abs(r['actual_volume']-r['forecast_volume']) for r in group))
    return dict(status='historical_research_only',weight=fit,train=summary(train),holdout=summary(holdout),
                by_position={p:summary([r for r in holdout if r['position']==p]) for p in sorted({r['position'] for r in holdout})})


def main(output):
    output.mkdir(parents=True,exist_ok=True)
    raw={}; provenance={}; errors={}; results={}
    for name in ASSETS:
        try:
            raw[name],provenance[name]=download(name)
            (output/(name+'.csv')).write_bytes(raw[name])
        except Exception as exc:
            errors[name]=str(exc)
    if not errors:
        try:
            games,teams=calendar(raw['schedule'])
            stats={}
            for y in LIMITS:
                stats.update(stat_rows(raw[f'player_{y}'],y,games))
            for kind in SPECS:
                matched,skips=matched_rows(raw[kind],kind,stats)
                pairs,excluded=build_pairs(matched,teams)
                results[kind]=dict(matched=len(matched),exclusions=skips,pair_exclusions=excluded,
                                   evaluation=evaluate(pairs))
                (output/(kind+'-pairs.json')).write_text(json.dumps(pairs,allow_nan=False))
        except Exception as exc:
            errors['evaluation']=str(exc)
    report=dict(research_only=True,provenance=provenance,errors=errors,results=results,
                warning='Retrospective published weekly data; publication timing unverified. Minimum-volume selection, not full player coverage. No live weights or forecasts.')
    (output/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps(report,indent=2,allow_nan=False))
    if errors:
        raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args().output)
