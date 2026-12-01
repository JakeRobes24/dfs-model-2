"""Acquire digest-pinned SportsDataverse NBA season exports and replay minutes.

Secondary ESPN lineage, not official NBA IDs, historical pregame receipts, or
live model input. Only exact schedule/box pairs enter the replay.
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timezone
import hashlib
import io
import json
from math import isfinite
from pathlib import Path
from statistics import mean
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

ROOT = 'https://github.com/sportsdataverse/sportsdataverse-data/releases/download/'
ASSETS = {
    'player_box_2026.csv': ('espn_nba_player_boxscores',17729581,'7a4868da67ae7f6ebfba23389e04220be2e3f69d2e56a3942c02aa56f1becc89'),
    'nba_schedule_2026.csv': ('espn_nba_schedules',9153001,'5a4a7473fce1c49d56382211c5955ad405f421d59869143b1d501e997e79223e'),
    'player_box_2027.csv': ('espn_nba_player_boxscores',3978474,'344f9bcf927765d5abc9173cba3b3dd2634a785a6b8f2e0d8a8b548822e907c0'),
    'nba_schedule_2027.csv': ('espn_nba_schedules',3753266,'640b59a1d105542767fd97b10822b0dcdec5de0658a3f3e299a3ee86dc87a1aa'),
}
# Separately reviewed GitHub release metadata. The original profile remains
# reproducible if its bytes are recovered. No profile falls back to another.
PROFILE_DELTAS = {
    'nov30-2010z': {'player_box_2027.csv': (
        'espn_nba_player_boxscores', 4160768,
        '6e23e2098e6137ce2bc8a95016d47e9c39626e4b2f4cb29de46431e2055f00b2',
    )},
}
CUTOFF=date(2026,11,30)
SCORE={'points':1,'rebounds':1.2,'assists':1.5,'steals':3,'blocks':3,'turnovers':-1}
SCHEDULE={'game_id','season','season_type','game_date','home_id','away_id','home_score','away_score','status_period','status_type_completed'}
BOX={'game_id','season','season_type','game_date','athlete_id','team_id','opponent_team_id','minutes','did_not_play','starter',*SCORE}
GRID=(0,.25,.5,.75,1)


def sha(b):return hashlib.sha256(b).hexdigest()


def download(name, folder, *, profile='original'):
    assets = ASSETS if profile=='original' else {**ASSETS, **PROFILE_DELTAS[profile]}
    tag,size,digest=assets[name]
    url=ROOT+tag+'/'+name
    def read_asset(request_url):
        headers = {'User-Agent': 'DFS-Model-2 historical-research', 'Cache-Control': 'no-cache'}
        with urlopen(Request(request_url, headers=headers), timeout=40) as response:
            return response.read(size + 1)

    try:
        raw = read_asset(url)
    except HTTPError as exc:
        if exc.code != 618 or 'jwt:expired' not in str(exc.reason).lower():
            raise
        exc.close()
        raw = read_asset(f'{url}?dfs_refresh={uuid4().hex}')
    if len(raw)!=size or sha(raw)!=digest:
        raise ValueError('Release asset changed or incomplete: '+name)
    (folder/name).write_bytes(raw)
    return dict(url=url,bytes=size,sha256=digest,observed_at=datetime.now(timezone.utc).isoformat())


def read(raw, fields):
    r=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if not r.fieldnames or len(set(r.fieldnames))!=len(r.fieldnames) or not fields<=set(r.fieldnames):
        raise ValueError('Missing or duplicate schema fields: '+str(fields-set(r.fieldnames or [])))
    return list(r)


def ident(v):
    if not isinstance(v,str) or not v.isdigit() or int(v)<=0:raise ValueError('Invalid ESPN identity')
    return v


def number(v):
    x=float(v)
    if not isfinite(x) or x<0:raise ValueError('Invalid nonnegative number')
    return x


def integer(v):
    x=number(v)
    if x!=int(x):raise ValueError('Invalid integer')
    return int(x)


def flag(v):
    if str(v).lower() in ('true','1'):return True
    if str(v).lower() in ('false','0'):return False
    raise ValueError('Unknown boolean flag')


def build(schedule_raw, box_raw, year, *, cutoff=CUTOFF, participation_rows=None):
    dates={}; teams=defaultdict(list); issues=Counter()
    for r in read(schedule_raw,SCHEDULE):
        if r['season']!=str(year) or r['season_type']!='2':continue
        day=date.fromisoformat(r['game_date'])
        if day>=cutoff:continue
        gid=ident(r['game_id']); a,h=ident(r['away_id']),ident(r['home_id'])
        if gid in dates or a==h:raise ValueError('Duplicate game or identical teams')
        complete=flag(r['status_type_completed'])
        dates[gid]=dict(day=day,teams=(a,h),complete=complete,
            period=integer(r['status_period']) if complete else None,
            scores={a:integer(r['away_score']),h:integer(r['home_score'])} if complete else {})
        for t in (a,h):teams[t].append(gid)
    grouped=defaultdict(list)
    for r in read(box_raw,BOX):
        if r['season']!=str(year) or r['season_type']!='2':continue
        day=date.fromisoformat(r['game_date'])
        if day>=cutoff:continue
        game=dates.get(r['game_id'])
        if game is None or not game['complete'] or game['day']!=day or (r['team_id'],r['opponent_team_id']) not in (game['teams'],game['teams'][::-1]):
            issues['unmatched_box_rows']+=1
            if game and game['complete']:game['conflict']=True
            continue
        grouped[r['game_id'],r['team_id']].append(r)
    verified={}
    for gid,g in dates.items():
        if not g['complete']:
            issues['unfinished_scheduled_games']+=1;continue
        pending={}
        if g.get('conflict') or not 4<=g['period']<=10:
            issues['conflicting_final_games']+=1;continue
        for team in g['teams']:
            try:
                rows=grouped[gid,team]; roster={}; played=[]
                for r in rows:
                    pid=ident(r['athlete_id'])
                    if pid in roster:raise ValueError('Duplicate player')
                    dnp=flag(r['did_not_play'])
                    if dnp:
                        if r['minutes'] not in ('','NA','NaN','null') and number(r['minutes'])!=0:
                            raise ValueError('DNP with positive minutes')
                        roster[pid]=None
                        continue
                    m=number(r['minutes'])
                    values={k:integer(r[k]) for k in SCORE}
                    started=flag(r['starter'])
                    if m>48+5*(g['period']-4):raise ValueError('Implausible minutes')
                    p=dict(minutes=m,points=values['points'],fd=sum(values[k]*w for k,w in SCORE.items()),started=started)
                    roster[pid]=p;played.append(p)
                expected=240+25*(g['period']-4)
                if (len(played)<5 or sum(p['started'] for p in played)!=5
                        or abs(sum(p['minutes'] for p in played)-expected)>len(played)*.5+1
                        or sum(p['points'] for p in played)!=g['scores'][team]):
                    raise ValueError('Incomplete or inconsistent team box')
                pending[team]=roster
            except (KeyError,ValueError,TypeError):
                issues['rejected_team_boxes']+=1
        if len(pending)==2:
            if set(pending[g['teams'][0]])&set(pending[g['teams'][1]]):
                issues['cross_team_identity_conflict']+=1;continue
            verified[gid]=pending
        else:issues['unverified_final_games']+=1
    pairs=[]
    for t,gids in teams.items():
        ordered=sorted(gids,key=lambda gid:(dates[gid]['day'],gid))
        for i,gid in enumerate(ordered):
            if gid not in verified or i<6:continue
            prev=ordered[i-6:i]
            days=[dates[k]['day'] for k in prev]
            if any(k not in verified for k in prev) or len(set(days))!=6 or max(days)>=dates[gid]['day']:
                issues['blocked_prior_team_window']+=1;continue
            for pid,p in verified[gid][t].items():
                if p is None:continue
                prior=[verified[k][t].get(pid) for k in prev]
                if any(x is None or x['minutes']<5 for x in prior) or p['minutes']<5:
                    issues['unsupported_played_player_window']+=1;continue
                m=[x['minutes'] for x in prior]; f=[x['fd'] for x in prior]
                pairs.append(dict(season=year,game=gid,team=t,id=pid,day=dates[gid]['day'].isoformat(),
                    actual_minutes=p['minutes'],actual_fd=p['fd'],m6=mean(m),m2=mean(m[-2:]),
                    m4=mean(m[-4:]),old4=mean(m[:4]),rate6=sum(f)/sum(m),rate2=sum(f[-2:])/sum(m[-2:]),
                    prior_games=prev,prior_days=[d.isoformat() for d in days]))
    if participation_rows is not None:
        from nba_hoopr_participation import build_participation
        participation,participation_excluded=build_participation(dates,teams,verified,year)
        participation_rows.extend(participation)
        issues.update({'participation_'+k:v for k,v in participation_excluded.items()})
    return pairs,dict(scheduled=len(dates),final=sum(g['complete'] for g in dates.values()),
        verified_games=len(verified),played_rows=sum(p is not None for g in verified.values() for r in g.values() for p in r.values()),
        explicit_dnp_rows=sum(p is None for g in verified.values() for r in g.values() for p in r.values()),
        pairs=len(pairs),excluded=dict(issues))


def score(rows,wm,wr,adaptive=False):
    if not rows:return {}
    by=defaultdict(list); am=[];af=[]
    for r in rows:
        w=.5 if adaptive and abs(r['m2']-r['old4'])>=4 else (0 if adaptive else wm)
        m=(1-w)*r['m6']+w*r['m2']
        f=m*((1-wr)*r['rate6']+wr*r['rate2'])
        em=abs(m-r['actual_minutes']); ef=abs(f-r['actual_fd'])
        am.append(em);af.append(ef);by[r['day']].append((em,ef))
    return dict(n=len(rows),games=len({r['game'] for r in rows}),dates=len(by),
        minutes_mae=mean(am),fd_mae=mean(af),
        equal_date_minutes_mae=mean(mean(x[0] for x in g) for g in by.values()),
        equal_date_fd_mae=mean(mean(x[1] for x in g) for g in by.values()))


def evaluate(train,test):
    if len(train)<100 or len(test)<100 or max(r['day'] for r in train)>=min(r['day'] for r in test):
        raise ValueError('Insufficient chronological cross-season support')
    wm=min(GRID,key=lambda w:(score(train,w,0)['equal_date_minutes_mae'],w))
    wr=min(GRID,key=lambda w:(score(train,wm,w)['equal_date_fd_mae'],w))
    return dict(fitted_minutes_weight=wm,fitted_rate_weight=wr,
        earlier_season={'baseline':score(train,0,0),'fitted':score(train,wm,wr)},
        later_season={'baseline':score(test,0,0),'minutes_only':score(test,wm,0),
            'rate_only':score(test,0,wr),'fitted':score(test,wm,wr),
            'fixed_adaptive_minutes':score(test,0,0,adaptive=True)},
        later_shifted={'baseline':score([r for r in test if abs(r['m2']-r['old4'])>=4],0,0),
            'fixed_adaptive_minutes':score([r for r in test if abs(r['m2']-r['old4'])>=4],0,0,adaptive=True)})


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--profile', choices=('original',*PROFILE_DELTAS), default='original')
    a=parser.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    meta={};report={'research_only':True,'release_profile':a.profile,'provenance':meta,'coverage':{},'errors':{}}
    try:
        for name in ASSETS:meta[name]=download(name,a.output,profile=a.profile)
        data={}; participation={2026:[],2027:[]}
        for year in (2026,2027):
            rows,coverage=build((a.output/f'nba_schedule_{year}.csv').read_bytes(),(a.output/f'player_box_{year}.csv').read_bytes(),year,participation_rows=participation[year])
            data[year]=rows;report['coverage'][year]=coverage
        report['evaluation']=evaluate(data[2026],data[2027])
        from nba_hoopr_participation import evaluate as evaluate_participation,evaluate_production
        report['participation_evaluation']=evaluate_participation(participation[2026],participation[2027])
        report['unconditional_production_evaluation']=evaluate_production(participation[2026],participation[2027])
        (a.output/'participation-replay.json').write_text(json.dumps(participation,allow_nan=False))
        (a.output/'matched-replay.json').write_text(json.dumps(data,allow_nan=False))
    except Exception as exc:
        report['errors']['acquisition_or_replay']=str(exc)
    (a.output/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    print(json.dumps(report,indent=2,allow_nan=False))
    if report['errors']:raise SystemExit(1)


if __name__=='__main__':main()
