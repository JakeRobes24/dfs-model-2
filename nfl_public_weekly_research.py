"""Public NFL weekly research benchmark. No live projection or deployment."""
import argparse
import csv
import hashlib
import io
import json
import math
import re
import urllib.request
from urllib.error import HTTPError
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from uuid import uuid4

YEARS=(2025,2026)
MAX_WEEK={2025:18,2026:11}
POSITIONS=('QB','RB','WR','TE')
GRID=(0,5,10,20,40,80)
BASE='https://github.com/nflverse/nflverse-data/releases/download/'
SOURCES={f'player_{y}':f'stats_player/stats_player_week_{y}.csv' for y in YEARS}
SOURCES.update({f'pressure_{y}':f'pfr_advstats/advstats_week_pass_{y}.csv' for y in YEARS})
METRICS={'rushing':('carries','rushing_yards'),'receiving':('targets','receiving_yards')}
COUNTS=('carries','targets','receptions','attempts','sacks_suffered')


def _download_asset(url, request_url):
    request=urllib.request.Request(request_url,headers={'User-Agent':'DFS research benchmark',
                                                       'Cache-Control':'no-cache'})
    with urllib.request.urlopen(request,timeout=60) as res:
        raw=res.read(25_000_001)
        if len(raw)>25_000_000 or not raw:
            raise ValueError('Empty/oversized public asset')
        meta=dict(url=url,sha256=hashlib.sha256(raw).hexdigest(),
                  size=len(raw),observed_at=datetime.now(timezone.utc).isoformat(),
                  last_modified=res.headers.get('Last-Modified'))
    return raw,meta


def download(name):
    url=BASE+SOURCES[name]
    try:
        return _download_asset(url, url)
    except HTTPError as exc:
        reason = str(exc.reason).lower()
        expired = exc.code == 618 and 'jwt:expired' in reason
        missing_blob = exc.code == 404 and 'specified blob does not exist' in reason
        if not (expired or missing_blob):
            raise
        exc.close()
        # One fresh redirect to the same configured public release asset.
        # A genuinely missing asset or repeated failure remains visible.
        return _download_asset(url, f'{url}?dfs_refresh={uuid4().hex}')


def parse_csv(raw):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
        raise ValueError('Invalid CSV header')
    return list(reader),reader.fieldnames


def num(value,integer=False,nonnegative=False):
    if value is None or value.strip() in ('','NA','NaN','null'):
        return None
    n=float(value)
    if not math.isfinite(n) or (integer and n!=int(n)) or (nonnegative and n<0):
        raise ValueError('Invalid numeric observation')
    return int(n) if integer else n


def parse_players(raw,year):
    rows,fields=parse_csv(raw)
    req={'season','week','season_type','team','opponent_team','player_id','position',
         'rushing_yards','receiving_yards',*COUNTS}
    if not req<=set(fields):
        raise ValueError('Missing player schema: '+','.join(sorted(req-set(fields))))
    out=[]; seen=set(); skipped=Counter()
    for row in rows:
        if row['season_type']!='REG' or int(row['season'])!=year or int(row['week'])>MAX_WEEK[year]:
            skipped['outside_scope']+=1; continue
        week=int(row['week']); team=row['team']; opp=row['opponent_team']; pid=row['player_id']
        if not 1<=week<=MAX_WEEK[year] or not team or not opp or team==opp or not re.fullmatch(r'00-\d+',pid):
            skipped['invalid_identity']+=1; continue
        key=(year,week,team,pid)
        if key in seen:
            raise ValueError('Duplicate player/team/week')
        seen.add(key)
        if row['position'] not in POSITIONS:
            skipped['non_skill_position']+=1; continue
        rec=dict(year=year,week=week,team=team,opponent=opp,id=pid,position=row['position'])
        rec.update({k:num(row[k],integer=True,nonnegative=k in COUNTS)
                    for k in (*COUNTS,'rushing_yards','receiving_yards')})
        if rec['targets'] is not None and rec['receptions'] is not None and rec['receptions']>rec['targets']:
            skipped['incoherent_receiving']+=1; continue
        out.append(rec)
    return out,dict(skipped)


def make_pairs(rows):
    by_player=defaultdict(dict); team_games=defaultdict(dict); pos_week=defaultdict(list)
    for r in rows:
        year,week,team=r['year'],r['week'],r['team']
        k=(year,team)
        if week in team_games[k] and team_games[k][week]!=r['opponent']:
            raise ValueError('Conflicting team opponent')
        team_games[k][week]=r['opponent']
        by_player[year,team,r['id']][week]=r
        pos_week[year,r['position']].append(r)
    pairs=[]; skipped=Counter()
    for r in rows:
        year,week,team,pid,position=(r[k] for k in ('year','week','team','id','position'))
        if position=='QB':
            continue
        schedule=sorted(w for w in team_games[year,team] if w<week)
        if len(schedule)<4:
            skipped['insufficient_team_history']+=1; continue
        weeks=schedule[-4:]
        history=[by_player[year,team,pid].get(w) for w in weeks]
        if any(x is None or x['position']!=position for x in history):
            skipped['missing_player_history']+=1; continue
        for metric,(v,y) in METRICS.items():
            if any(x[v] is None or x[y] is None for x in history+[r]):
                skipped['missing_component']+=1; continue
            pv=sum(x[v] for x in history); py=sum(x[y] for x in history)
            if pv<4:
                skipped['insufficient_prior_opportunities']+=1; continue
            peers=[x for x in pos_week[year,position] if x['week']<week and x['id']!=pid
                   and x[v] is not None and x[y] is not None]
            peer_v=sum(x[v] for x in peers)
            if peer_v<=0:
                skipped['missing_peer_denominator']+=1; continue
            # Prior-only positional rate, excluding the focal player.
            pool=sum(x[y] for x in peers)/peer_v
            pairs.append(dict(year=year,week=week,team=team,opponent=r['opponent'],
                id=pid,position=position,metric=metric,history_weeks=weeks,
                prior_n=pv,prior_yards=py,position_rate=pool,
                actual_n=r[v],actual_yards=r[y]))
    return pairs,dict(skipped)


def predicted_rate(r,k):
    return (r['prior_yards']+k*r['position_rate'])/(r['prior_n']+k)


def evaluate(pairs):
    result={}
    for metric in METRICS:
        train=[r for r in pairs if r['metric']==metric and r['year']==2025]
        test=[r for r in pairs if r['metric']==metric and r['year']==2026]
        if len(train)<100 or len(test)<50:
            raise ValueError('Insufficient matched weekly rows')
        def yard_mae(g,k):
            # Predicted volume is four-game mean, never actual target volume.
            return mean(abs(r['actual_yards']-r['prior_n']/4*predicted_rate(r,k)) for r in g)
        losses=[yard_mae(train,k) for k in GRID]
        fit=next(k for k,loss in zip(GRID,losses) if loss<=min(losses)+1e-12)
        def summary(g):
            if not g: return None
            conditional=[r for r in g if r['actual_n']>0]
            def rate_mae(k):
                return mean(abs(r['actual_yards']/r['actual_n']-predicted_rate(r,k)) for r in conditional) if conditional else None
            return dict(n=len(g),unique_players=len({r['id'] for r in g}),
                volume_mae=mean(abs(r['actual_n']-r['prior_n']/4) for r in g),
                yards_baseline=yard_mae(g,0),yards_adjusted=yard_mae(g,fit),
                rate_n=len(conditional),rate_baseline=rate_mae(0),rate_adjusted=rate_mae(fit))
        result[metric]=dict(fit=fit,training_n=len(train),training_mae=losses,
            evaluation=summary(test),by_position={p:summary([r for r in test if r['position']==p]) for p in POSITIONS if p!='QB'},
            by_week={str(w):summary([r for r in test if r['week']==w]) for w in sorted({r['week'] for r in test})})
    return result


def inspect_pressure(raw,year):
    rows,fields=parse_csv(raw)
    required={'season','week','game_id','team','opponent','times_pressured'}
    if not required<=set(fields):
        return dict(status='schema_mismatch',fields=fields,missing=sorted(required-set(fields)))
    rate_field=next((k for k in ('times_pressured_pct','pressure_pct') if k in fields),None)
    identity=next((k for k in ('pfr_player_id','pfr_id') if k in fields),None)
    if identity is None:
        return dict(status='no_stable_id',fields=fields)
    values=[]; seen=set(); missing=0
    for r in rows:
        if int(r['season'])!=year or not 1<=int(r['week'])<=MAX_WEEK[year]:
            continue
        if r.get('game_type','REG')!='REG':
            continue
        k=(r['game_id'],r['team'],r[identity])
        if not all(k) or not r['opponent'] or r['team']==r['opponent'] or k in seen:
            raise ValueError('Invalid/duplicate pressure identity')
        seen.add(k)
        v=num(r['times_pressured'],integer=True,nonnegative=True)
        if v is None:
            missing+=1; continue
        values.append(dict(game_id=k[0],team=k[1],id=k[2],opponent=r['opponent'],
                           week=int(r['week']),pressures=v,
                           reported_rate=num(r[rate_field]) if rate_field else None))
    return dict(status='coverage_only',n=len(values),missing=missing,rate_field=rate_field,
                fields=fields,rows=values,
                warning='PFR pressure rate denominator/units not harmonized; not OL attribution.')


def main(output):
    output.mkdir(parents=True,exist_ok=True)
    all_rows=[]; provenance={}; exclusions={}; pressure={}; errors={}
    for name in SOURCES:
        year=int(name[-4:])
        try:
            raw,meta=download(name)
            provenance[name]=meta
            (output/(name+'.csv')).write_bytes(raw)
            if name.startswith('player'):
                rows,skip=parse_players(raw,year)
                all_rows.extend(rows); exclusions[name]=skip
            else:
                pressure[str(year)]=inspect_pressure(raw,year)
        except Exception as exc:
            errors[name]=str(exc)
    result=dict(research_only=True,source_provenance=provenance,errors=errors,
                player_rows=len(all_rows),player_exclusions=exclusions,pressure=pressure)
    if not any(k.startswith('player') for k in errors):
        try:
            pairs,skip=make_pairs(all_rows)
            result.update(pair_count=len(pairs),pair_exclusions=skip,benchmarks=evaluate(pairs))
            (output/'paired-forecasts.json').write_text(json.dumps(pairs,allow_nan=False))
        except Exception as exc:
            errors['benchmark']=str(exc)
    (output/'summary.json').write_text(json.dumps(result,indent=2,allow_nan=False))
    compact=dict(result,pressure={k:{x:y for x,y in v.items() if x!='rows'} for k,v in pressure.items()})
    print(json.dumps(compact,indent=2,allow_nan=False))
    if errors or 'benchmarks' not in result:
        raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args().output)
