"""Forward NFL passing/rushing rate transfer, at identical DAILY workload.

Research-only component subtotals. Frozen historical strengths; no lineup
selection, availability prediction, or alteration of reviewed projections.
"""
import argparse
from collections import Counter
import hashlib
import json
from math import isfinite, expm1
from pathlib import Path
import pandas as pd
from nfl_daily_audit import audit_nfl_daily,game,team,raw_bytes
from nfl_receiving_shadow_capture import _stamp,_crosswalk,_kickoffs
from nfl_joint_workload_efficiency import load

VERSION='2026-11-30-nfl-pass-rush-transfer-v1'
DECLARED=_stamp('2026-12-01T00:00:00-05:00')
FIELDS={'QB':('attempts','completions','passing_yards','passing_tds','passing_interceptions'),
        'RB':('carries','rushing_yards','rushing_tds')}
DAILY={'attempts':'pass_attempts','completions':'completions','passing_yards':'passing_yards',
       'passing_tds':'passing_td','passing_interceptions':'interceptions',
       'carries':'rushing_attempts','rushing_yards':'rushing_yards','rushing_tds':'rushing_td'}
WEIGHTS={'QB':{'passing_yards':.04,'passing_tds':4.,'passing_interceptions':-1.},
         'RB':{'rushing_yards':.1,'rushing_tds':6.}}
STRENGTHS={'QB':{'completions':160,'passing_yards':80,'passing_tds':160,'passing_interceptions':160},
           'RB':{'rushing_yards':20,'rushing_tds':80}}
EVENT_STRENGTH={'passing_tds':160,'passing_interceptions':160,'rushing_tds':160}
RB_YPC=10760/2378

def _num(x):
    return type(x) in (int,float) and isfinite(x)

def valid_counts(d,pos,actual=False):
    if not all(_num(d.get(k)) for k in FIELDS[pos]):return False
    n=d[FIELDS[pos][0]]
    if n<0 or (actual and any(d[k]!=int(d[k]) for k in FIELDS[pos])):return False
    if pos=='QB':
        c,y,t,i=(d[k] for k in FIELDS[pos][1:])
        return 0<=t<=c<=n and 0<=i<=n-c and (c>0 or y==0)
    y,t=(d[k] for k in FIELDS[pos][1:])
    return 0<=t<=n and (n>0 or y==0)

def _pack(d,pos,event_counts=None):
    e=event_counts if event_counts is not None else d
    return dict(components=d,subtotal=sum(w*d[k] for k,w in WEIGHTS[pos].items()),
                probabilities={k:-expm1(-e[k]) for k in FIELDS[pos] if k in EVENT_STRENGTH})

def forecasts(pos,daily,history,peer):
    """Apply frozen strengths at a common workload; count/event fits separate."""
    if pos not in FIELDS or len(history)!=4 or not valid_counts(daily,pos):return None
    if not all(valid_counts(h,pos,True) for h in history):return None
    fields=FIELDS[pos];v=fields[0]
    prior={k:sum(h[k] for h in history) for k in fields}
    if prior[v]<(40 if pos=='QB' else 4) or not valid_counts(peer,pos,True) or peer[v]<=0:return None
    if pos=='QB' and any(h[v]<10 for h in history):return None
    volume=daily[v]
    def rate(k,strength):
        pool=RB_YPC if k=='rushing_yards' else peer[k]/peer[v]
        return volume*(prior[k]+strength*pool)/(prior[v]+strength)
    personal={v:volume,**{k:rate(k,0) for k in fields[1:]}}
    pooled={v:volume,**{k:rate(k,STRENGTHS[pos][k]) for k in fields[1:]}}
    events={k:rate(k,EVENT_STRENGTH[k]) for k in fields if k in EVENT_STRENGTH}
    return {'daily':_pack(daily,pos),'personal':_pack(personal,pos),'pooled':_pack(pooled,pos,events)}

def _history(archive,season,week,teams):
    # load() has already checked the eight exact source hashes. Keep QB and RB
    # source fields; do not silently infer zero from missing weekly rows.
    cols=['game_id','team','opponent_team','season','week','season_type','player_id','position',*set(sum((list(v) for v in FIELDS.values()),[]))]
    stats=pd.read_csv(archive/f'player_{season}.csv',usecols=cols)
    stats=stats[(stats.season==season)&(stats.week<week)&(stats.season_type=='REG')&stats.position.isin(FIELDS)]
    stats=stats[[teams.get((r.season,r.team,r.week))==(r.game_id,r.opponent_team) for r in stats.itertuples()]]
    ids=pd.read_csv(archive/'players.csv',usecols=['gsis_id','pfr_id']).dropna().drop_duplicates()
    ids=ids[~ids.gsis_id.duplicated(False)&~ids.pfr_id.duplicated(False)]
    snaps=pd.read_csv(archive/f'snaps_{season}.csv',usecols=['game_id','team','opponent','season','week','game_type','pfr_player_id','offense_snaps','offense_pct'])
    snaps=snaps[(snaps.season==season)&(snaps.week<week)&(snaps.game_type=='REG')]
    snaps=snaps[[teams.get((r.season,r.team,r.week))==(r.game_id,r.opponent) for r in snaps.itertuples()]]
    snaps=snaps.merge(ids,left_on='pfr_player_id',right_on='pfr_id',validate='many_to_one').rename(columns={'gsis_id':'player_id'})
    if stats.duplicated(['game_id','team','player_id']).any() or snaps.duplicated(['game_id','team','player_id']).any():raise ValueError('Duplicate historical player game')
    merged=stats.merge(snaps[['game_id','team','player_id','offense_snaps','offense_pct']],on=['game_id','team','player_id'],validate='one_to_one')
    result={}
    for r in merged.to_dict('records'):
        pos=r['position']; counts={k:float(r[k]) for k in FIELDS[pos]}
        if not valid_counts(counts,pos,True) or not _num(r['offense_snaps']) or r['offense_snaps']<=0 or counts[FIELDS[pos][0]]>r['offense_snaps']:continue
        result[r['game_id'],r['team'],r['player_id']]=dict(position=pos,counts=counts,snap_pct=r['offense_pct'])
    return result

def build_capture(archive,contest_raw,daily_raw,identity_raw,*,contest_id,season,week,captured_at,single_game=False):
    if type(week) is not int or not 5<=week<=18 or type(season) is not int or season<2026:raise ValueError('Invalid season/week')
    cap=_stamp(captured_at)
    audit=audit_nfl_daily(contest_raw,daily_raw,contest_id=contest_id,single_game=single_game)
    pool={p['player_id']:p for p in audit['players']}
    identities=_crosswalk(identity_raw,{k:team(p['team']) for k,p in pool.items()},cap)
    manifest=json.loads((archive/'summary.json').read_text())['provenance']
    years={int(k.split('_')[1]) for k in manifest if k.startswith('player_') and k.split('_')[1].isdigit()}
    if season not in years or any(y>season for y in years):raise ValueError('Wrong history seasons')
    source,teams,_,_,_=load(archive,limits={y:18 if y<season else week-1 for y in years})
    schedule=pd.read_csv(archive/'schedule.csv')
    tips=_kickoffs(schedule,season,week,{game(p['game']) for p in pool.values()},cap)
    history=_history(archive,season,week,teams)
    # Select the last four SCHEDULED earlier team games, not merely four
    # available stat rows. Missing earlier final data blocks the player.
    earlier=schedule[(schedule.season==season)&(schedule.week<week)&(schedule.game_type=='REG')]
    status={};predictions=[]
    for pid,p in pool.items():
        pos=p['positions'][0];club=team(p['team']);reason=None
        if pos not in FIELDS:reason='unsupported_position'
        elif p['status']=='out':reason='contest_out'
        elif p['status'] not in ('','healthy','active','available','none','probable','unknown',None):reason='uncertain_contest_status'
        elif p['issues']:reason='unverified_daily'
        elif pid not in identities:reason='unverified_identity'
        if reason:status[pid]=reason;continue
        gid=identities[pid]['gsis_id']
        own=earlier[(earlier.home_team.map(team)==club)|(earlier.away_team.map(team)==club)].sort_values('week').tail(4)
        if len(own)!=4 or not own.week.is_unique or any(teams.get((season,club,int(r.week)),(None,))[0]!=r.game_id for r in own.itertuples()):
            status[pid]='incomplete_team_schedule';continue
        past=[history.get((r.game_id,club,gid)) for r in own.itertuples()]
        if any(h is None or h['position']!=pos for h in past) or (pos=='QB' and any(not _num(h['snap_pct']) or h['snap_pct']<.65 for h in past)):
            status[pid]='insufficient_or_unstable_history';continue
        peers=[r['counts'] for (g,t,i),r in history.items() if i!=gid and r['position']==pos]
        peer={k:sum(r[k] for r in peers) for k in FIELDS[pos]}
        daily={k:p['offensive_components'].get(DAILY[k]) for k in FIELDS[pos]}
        f=forecasts(pos,daily,[r['counts'] for r in past],peer)
        if f is None:status[pid]='incoherent_or_low_volume';continue
        status[pid]='forecast'
        predictions.append(dict(id=pid,game=game(p['game']),team=club,position=pos,identity=identities[pid],daily_row=p['daily_row'],prior_games=own.game_id.tolist(),forecasts=f))
    return dict(schema=VERSION,status='shadow',contest_id=str(contest_id),season=season,week=week,single_game=single_game,
        captured_at=cap.isoformat(),scheduled_kickoffs=tips,history_cutoff_week=week-1,
        hashes={'contest':audit['contest_sha256'],'daily':audit['daily_sha256'],'identities':hashlib.sha256(raw_bytes(identity_raw)).hexdigest(),
                'history':{k:v['sha256'] for k,v in source.items()}},
        coverage={'contest_players':len(pool),'predicted':len(predictions),'excluded':dict(Counter(v for v in status.values() if v!='forecast'))},
        player_status=status,projections=predictions)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('archive','contest','daily','identities','output'):p.add_argument('--'+k,type=Path,required=True)
    p.add_argument('--contest-id',required=True);p.add_argument('--season',type=int,required=True);p.add_argument('--week',type=int,required=True);p.add_argument('--captured-at',required=True);p.add_argument('--single-game',action='store_true')
    a=p.parse_args();r=build_capture(a.archive,a.contest.read_bytes(),a.daily.read_bytes(),a.identities.read_bytes(),contest_id=a.contest_id,season=a.season,week=a.week,captured_at=a.captured_at,single_game=a.single_game)
    a.output.write_text(json.dumps(r,indent=2,allow_nan=False)+'\n')
if __name__=='__main__':main()
