"""Schedule- and count-matched Next Gen Stats historical efficiency benchmark.

Same NFL tracking lineage through nflverse. Weekly observations only; missing
threshold-censored rows are never zero. No live fantasy points or weights.
"""
import argparse
import csv
import gzip
import hashlib
import io
import os
import urllib.request
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import mean
import re
from urllib.error import HTTPError
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

import nfl_public_weekly_research as base
from nfl_snap_pressure_research import calendar, records

LIMITS = {2025: 18, 2026: 11}
SPECS = {
    'passing': ('attempts', 'completions', 'expected_completion_percentage'),
    'rushing': ('rush_attempts', 'rush_yards', 'expected_rush_yards'),
    'receiving': ('targets', 'yards', 'avg_expected_yac'),
}
COUNTING_CHANNELS = {
    'passing': (('QB',),'attempts','completions'),
    'rushing': (('RB',),'carries','rushing_yards'),
    'receiving': (('RB','WR','TE'),'targets','receiving_yards'),
}
GRID = (0., .25, .5, .75, 1.)
ASSETS = {f'player_{y}': f'stats_player/stats_player_week_{y}.csv' for y in LIMITS}
ASSETS['schedule'] = 'schedules/games.csv'


RELEASE_API = 'https://api.github.com/repos/nflverse/nflverse-data/releases/tags/nextgen_stats'
RELEASE_BASE = base.BASE + 'nextgen_stats/'
FORMATS = ('csv', 'csv.gz', 'parquet')
MAX_NORMALIZED = 64 * 1024 * 1024


def release_assets():
    """Use the public release manifest; do not probe unrelated endpoints."""
    def get(url):
        req = urllib.request.Request(url, headers={'User-Agent':'DFS research benchmark',
                                                   'Accept':'application/vnd.github+json'})
        token = os.environ.get('NGS_RELEASE_TOKEN')
        if token:
            req.add_unredirected_header('Authorization', f'Bearer {token}')
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read(4_000_001)
        if len(raw) > 4_000_000:
            raise ValueError('Release manifest too large')
        return json.loads(raw)
    release = get(RELEASE_API)
    if release.get('tag_name') != 'nextgen_stats' or type(release.get('id')) is not int:
        raise ValueError('Unexpected NGS release identity')
    assets = []
    for page in range(1, 11):
        rows = get('https://api.github.com/repos/nflverse/nflverse-data/releases/'
                   +str(release['id'])+'/assets?per_page=100&page='+str(page))
        if not isinstance(rows,list):
            raise ValueError('Invalid release asset list')
        assets.extend(rows)
        if len(rows)<100:
            return assets
    raise ValueError('Release inventory exceeds bounded pagination')


def choose_assets(assets, kind):
    """Select complete season-specific pair or a documented all-season asset."""
    if kind not in SPECS:
        raise ValueError('Unknown stat type')
    names = {}
    for a in assets:
        name = a.get('name')
        if isinstance(name,str) and a.get('browser_download_url') == RELEASE_BASE+name:
            if name in names:
                raise ValueError('Duplicate release asset name')
            names[name]=a
    def pick(stems):
        return next((stem+'.'+fmt for stem in stems for fmt in FORMATS
                     if stem+'.'+fmt in names),None)
    season_names = [pick((f'ngs_{year}_{kind}',f'ngs_{kind}_{year}')) for year in LIMITS]
    if all(season_names):
        return season_names
    full = pick((f'ngs_{kind}',))
    if full:
        return [full]
    raise ValueError(f'No complete supported release assets for {kind}: {season_names}')


def normalize_csv(raw, name):
    if name.endswith('.csv.gz'):
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as f:
            out=f.read(MAX_NORMALIZED+1)
    elif name.endswith('.parquet'):
        import pyarrow.parquet as pq
        table=pq.read_table(io.BytesIO(raw))
        buf=io.StringIO()
        writer=csv.DictWriter(buf,fieldnames=table.column_names)
        writer.writeheader()
        for batch in table.to_batches(max_chunksize=2048):
            for row in batch.to_pylist():
                writer.writerow({k:int(v) if isinstance(v,float) and v.is_integer() and k in ('season','week') else v
                                 for k,v in row.items()})
            if buf.tell()>MAX_NORMALIZED:
                raise ValueError('Normalized NGS data too large')
        out=buf.getvalue().encode()
    elif name.endswith('.csv'):
        out=raw
    else:
        raise ValueError('Unsupported NGS format')
    if not out or len(out)>MAX_NORMALIZED:
        raise ValueError('Empty or oversized normalized asset')
    return out


def merge_assets(raws):
    rows=[]; fields=None
    for raw in raws:
        data,header=base.parse_csv(raw)
        if fields is None:
            fields=header
        elif set(header)!=set(fields):
            raise ValueError('NGS season schemas disagree')
        rows.extend(data)
    if fields is None:
        raise ValueError('No NGS assets')
    buf=io.StringIO()
    w=csv.DictWriter(buf,fieldnames=fields)
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode()


def download_url(url):
    try:
        return base._download_asset(url,url)
    except HTTPError as exc:
        if exc.code != 618 or 'jwt:expired' not in str(exc.reason).lower():
            raise
        exc.close()
        return base._download_asset(url,f'{url}?dfs_refresh={uuid4().hex}')


def download(name):
    return download_url(base.BASE + ASSETS[name])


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
                          recent_volume=mean(h['n'] for h in history[-2:]),
                          baseline_rate=sum(h['actual'] for h in history)/volume,
                          ngs_rate=sum(h['expected'] for h in history)/volume,
                          actual=current['actual'],actual_volume=current['n']))
    return pairs,dict(skip)


def historical_coverage(kind, stats, matched, pairs):
    """Positive-opportunity counting-stat denominator, not a DFS player pool."""
    positions, volume, _ = COUNTING_CHANNELS[kind]
    output = []
    pair_keys = {(r['year'],r['week'],r['team'],r['id']) for r in pairs}
    for year in LIMITS:
        for pos in positions:
            universe = {k for k,r in stats.items() if k[0]==year and r['position']==pos
                        and r.get(volume) is not None and r[volume]>0}
            n = len(universe)
            hits = len(universe.intersection(matched))
            evaluated = len(universe.intersection(pair_keys))
            output.append(dict(year=year,position=pos,positive_opportunity_rows=n,
                               matched_tracking_rows=hits,unmatched_tracking_rows=n-hits,
                               four_game_pairs=evaluated,
                               matched_pct=100*hits/n if n else None))
    return output


def build_counting_pairs(kind, stats, tracked, teams):
    """Use prior counting workload even when NGS did not publish a target week."""
    positions, volume, outcome = COUNTING_CHANNELS[kind]
    pairs = []
    exclusions = Counter()

    def usable(row, position):
        return (row is not None and row['position'] == position
                and row[volume] is not None and row[outcome] is not None
                and (row[volume] > 0 or row[outcome] == 0)
                and any((row[k] or 0) > 0 for k in ('attempts','carries','targets')))

    for (year,week,team,player), actual in sorted(stats.items()):
        pos = actual['position']
        if pos not in positions or not usable(actual,pos):
            continue
        prior = sorted(w for w in teams.get((year,team),{}) if w < week)[-4:]
        keys = [(year,w,team,player) for w in prior]
        history = [stats.get(k) for k in keys]
        if len(prior) < 4 or not all(usable(row,pos) for row in history):
            exclusions['incomplete_prior_counting_window'] += 1
            continue
        linked = [tracked[k] for k in keys if k in tracked]
        if len(linked) < 2:
            exclusions['fewer_than_two_prior_tracking_rows'] += 1
            continue
        prior_volume = sum(row[volume] for row in history)
        tracked_volume = sum(row['n'] for row in linked)
        counting_rate = sum(row[outcome] for row in history)/prior_volume
        # Apply the expected-minus-observed correction on the same tracked
        # opportunities and scale by their share of all known opportunities.
        # The remaining prior volume retains its counting-stat rate.
        adjusted_rate = counting_rate + sum(row['expected']-row['actual'] for row in linked)/prior_volume
        if kind == 'passing':
            adjusted_rate = min(1.,max(0.,adjusted_rate))
        pairs.append(dict(year=year,week=week,team=team,id=player,game=actual['game'],position=pos,
                          history_weeks=prior,forecast_volume=prior_volume/4,
                          recent_volume=mean(row[volume] for row in history[-2:]),
                          baseline_rate=counting_rate,ngs_rate=adjusted_rate,
                          actual=actual[outcome],actual_volume=actual[volume],
                          prior_tracked_games=len(linked),prior_tracked_volume=tracked_volume,
                          target_tracked=(year,week,team,player) in tracked))
    return pairs,dict(exclusions)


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
        # Actual-volume errors isolate efficiency retrospectively. These must
        # never be used as pregame projected counts or as a selection input.
        def conditional(w):
            return mean(abs(r['actual']-r['actual_volume']*((1-w)*r['baseline_rate']+w*r['ngs_rate']))
                        for r in group)
        return dict(n=len(group),players=len({r['id'] for r in group}),
                    baseline_mae=loss(group,0),candidate_mae=loss(group,fit),
                    conditional_actual_volume_baseline_mae=conditional(0),
                    conditional_actual_volume_candidate_mae=conditional(fit),
                    volume_mae=mean(abs(r['actual_volume']-r['forecast_volume']) for r in group))
    return dict(status='historical_research_only',weight=fit,train=summary(train),holdout=summary(holdout),
                by_position={p:summary([r for r in holdout if r['position']==p]) for p in sorted({r['position'] for r in holdout})})


def evaluate_workload_efficiency(rows):
    """Fit opportunity counts and count-conditional efficiency separately."""
    train = [r for r in rows if r['year'] == 2025]
    holdout = [r for r in rows if r['year'] == 2026]
    if len(train) < 50 or len(holdout) < 25:
        return dict(status='insufficient_support',train_n=len(train),holdout_n=len(holdout))

    def volume(row, weight):
        return row['forecast_volume'] + weight*(row['recent_volume']-row['forecast_volume'])

    def rate(row, weight):
        return row['baseline_rate'] + weight*(row['ngs_rate']-row['baseline_rate'])

    def volume_loss(group, weight):
        return mean(abs(r['actual_volume']-volume(r,weight)) for r in group)

    def conditional_loss(group, weight):
        return mean(abs(r['actual']-r['actual_volume']*rate(r,weight)) for r in group)

    vw = min(GRID,key=lambda w:(volume_loss(train,w),w))
    rw = min(GRID,key=lambda w:(conditional_loss(train,w),w))

    def summary(group):
        policies = {'baseline':(0,0),'workload_only':(vw,0),
                    'efficiency_only':(0,rw),'combined':(vw,rw)}
        losses = {name:mean(abs(r['actual']-volume(r,v)*rate(r,e)) for r in group)
                  for name,(v,e) in policies.items()}
        return dict(n=len(group),players=len({r['id'] for r in group}),
                    volume_mae={'baseline':volume_loss(group,0),'fitted':volume_loss(group,vw)},
                    actual_volume_diagnostic_mae={'baseline':conditional_loss(group,0),
                                                  'fitted':conditional_loss(group,rw)},
                    projected_volume_mae_by_policy=losses)

    result = dict(status='historical_research_only',weights={'volume':vw,'efficiency':rw},
                train=summary(train),holdout=summary(holdout),
                holdout_by_week={w:summary([r for r in holdout if r['week']==w])
                                 for w in sorted({r['week'] for r in holdout})},
                holdout_by_position={p:summary([r for r in holdout if r['position']==p])
                                     for p in sorted({r['position'] for r in holdout})})
    if all('target_tracked' in r for r in holdout):
        cohorts = {'target_tracked':[r for r in holdout if r['target_tracked']],
                   'target_untracked':[r for r in holdout if not r['target_tracked']],
                   'zero_target_channel':[r for r in holdout if r['actual_volume']==0]}
        result['coverage_cohorts'] = {k:summary(v) if v else {'n':0} for k,v in cohorts.items()}
    return result


def evaluate_prior_coverage(rows):
    """Let forecast-time tracking coverage choose strength using only 2025."""
    train = [r for r in rows if r['year']==2025]
    holdout = [r for r in rows if r['year']==2026]
    if len(train)<50 or len(holdout)<25:
        return {'status':'insufficient_support'}

    def high(row):
        return row['prior_tracked_volume'] >= .75*4*row['forecast_volume']

    def rate(row, weight):
        return row['baseline_rate'] + weight*(row['ngs_rate']-row['baseline_rate'])

    def fit(group):
        return min(GRID,key=lambda w:(mean(abs(r['actual']-r['actual_volume']*rate(r,w))
                                          for r in group),w))

    fixed = fit(train)
    train_groups = {band:[r for r in train if high(r)==band] for band in (False,True)}
    weights = {band:fit(items) if len(items)>=50 else fixed for band,items in train_groups.items()}

    def scores(group):
        if not group:
            return {'n':0}
        policies = {'counting':lambda r:0,'fixed':lambda r:fixed,'coverage_conditioned':lambda r:weights[high(r)]}
        return dict(n=len(group),mae={k:mean(abs(r['actual']-r['forecast_volume']*rate(r,w(r))) for r in group)
                                      for k,w in policies.items()})

    return dict(status='historical_research_only',fixed_weight=fixed,
                low_weight=weights[False],high_weight=weights[True],
                fit_rows=[len(train_groups[False]),len(train_groups[True])],
                holdout=scores(holdout),low=scores([r for r in holdout if not high(r)]),
                high=scores([r for r in holdout if high(r)]))


def archive_inputs(path, expected_sha):
    """Rebuild from hash-checked source bytes, never from stored pair outcomes."""
    with path.open('rb') as source:
        if hashlib.file_digest(source,'sha256').hexdigest() != expected_sha:
            raise ValueError('NGS archive SHA-256 mismatch')
        with ZipFile(source) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError('Duplicate NGS archive member')

            def member(name):
                if archive.getinfo(name).file_size > MAX_NORMALIZED:
                    raise ValueError(f'Oversized NGS archive member: {name}')
                return archive.read(name)

            provenance = json.loads(member('summary.json'))['provenance']
            assets = json.loads(member('ngs-release-assets.json'))

            def verified_member(name, key):
                payload = member(name)
                meta = provenance[key]
                if len(payload) != meta['size'] or hashlib.sha256(payload).hexdigest() != meta['sha256']:
                    raise ValueError(f'NGS source fingerprint mismatch: {name}')
                return payload

            raw = {key:verified_member(key+'.csv',key) for key in ASSETS}
            for kind in SPECS:
                selected = choose_assets(assets,kind)
                normalized = merge_assets([normalize_csv(verified_member(name,name),name)
                                           for name in selected])
                if provenance[kind+'_normalized'] != {
                    'sha256':hashlib.sha256(normalized).hexdigest(),'assets':selected,
                }:
                    raise ValueError(f'NGS normalized fingerprint mismatch: {kind}')
                raw[kind] = normalized
    return raw, provenance


def download_inputs(output):
    output.mkdir(parents=True,exist_ok=True)
    raw={}; provenance={}; errors={}
    for name in ASSETS:
        try:
            raw[name],provenance[name]=download(name)
            (output/(name+'.csv')).write_bytes(raw[name])
        except Exception as exc:
            errors[name]=str(exc)
    try:
        assets=release_assets()
        (output/'ngs-release-assets.json').write_text(json.dumps(assets,indent=2))
    except Exception as exc:
        assets=[]
        errors['release_inventory']=str(exc)
    for kind in SPECS:
        try:
            names=choose_assets(assets,kind)
            normalized=[]
            for name in names:
                payload,meta=download_url(RELEASE_BASE+name)
                provenance[name]=meta
                (output/name).write_bytes(payload)
                normalized.append(normalize_csv(payload,name))
            raw[kind]=merge_assets(normalized)
            provenance[kind+'_normalized']={'sha256':hashlib.sha256(raw[kind]).hexdigest(),'assets':names}
        except Exception as exc:
            errors[kind]=str(exc)
    return raw, provenance, errors


def main(output, archive=None, archive_sha256=None):
    output.mkdir(parents=True,exist_ok=True)
    result_metadata = {}
    if archive is None:
        raw, provenance, errors = download_inputs(output)
    else:
        try:
            raw, provenance = archive_inputs(archive,archive_sha256)
            errors = {}
            result_metadata['archive_sha256'] = archive_sha256
        except (OSError, ValueError, KeyError, BadZipFile) as exc:
            raw, provenance, errors = {}, {}, {'archive':str(exc)}
    results={}
    stats=None
    try:
        games,teams=calendar(raw['schedule'])
        stats={}
        for y in LIMITS:
            stats.update(stat_rows(raw[f'player_{y}'],y,games))
    except Exception as exc:
        stats=None
        errors['counting_stats']=str(exc)
    if stats is not None:
        for kind in SPECS:
            if kind not in raw:
                continue
            try:
                matched,skips=matched_rows(raw[kind],kind,stats)
                pairs,excluded=build_pairs(matched,teams)
                expanded,expanded_exclusions=build_counting_pairs(kind,stats,matched,teams)
                results[kind]=dict(matched=len(matched),exclusions=skips,pair_exclusions=excluded,
                                   coverage=historical_coverage(kind,stats,matched,pairs),
                                   evaluation=evaluate(pairs),
                                   workload_efficiency_evaluation=evaluate_workload_efficiency(pairs),
                                   counting_pair_exclusions=expanded_exclusions,
                                   expanded_counting_evaluation=evaluate_workload_efficiency(expanded),
                                   prior_coverage_evaluation=evaluate_prior_coverage(expanded))
                (output/(kind+'-pairs.json')).write_text(json.dumps(pairs,allow_nan=False))
                (output/(kind+'-counting-pairs.json')).write_text(json.dumps(expanded,allow_nan=False))
            except Exception as exc:
                errors[kind+'_evaluation']=str(exc)
    report=dict(research_only=True,provenance=provenance,errors=errors,results=results,**result_metadata,
                warning='Retrospective published weekly data; publication timing unverified. Minimum-volume selection, not full player coverage. No live weights or forecasts.')
    (output/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False))
    print(json.dumps(report,indent=2,allow_nan=False))
    if errors:
        raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--archive',type=Path)
    parser.add_argument('--archive-sha256')
    args=parser.parse_args()
    if (args.archive is not None or args.archive_sha256 is not None) and (
        args.archive is None or not re.fullmatch(r'[0-9a-f]{64}',args.archive_sha256 or '')
    ):
        parser.error('--archive and a 64-character --archive-sha256 must be supplied together')
    main(args.output,args.archive,args.archive_sha256)
