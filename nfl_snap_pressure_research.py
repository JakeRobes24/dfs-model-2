"""Schedule-verified NFL workload and pressure research; no live scoring."""
import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
import nfl_public_weekly_research as base

EXTRA={'players':'players/players.csv','schedule':'schedules/games.csv',
       **{f'snaps_{y}':f'snap_counts/snap_counts_{y}.csv' for y in base.YEARS}}
GRID=(0,.25,.5,.75,1)


def records(raw,required):
    rows,fields=base.parse_csv(raw)
    if not set(required)<=set(fields):
        raise ValueError('Missing schema: '+','.join(sorted(set(required)-set(fields))))
    return rows


def calendar(raw):
    by_game={}; by_team=defaultdict(dict)
    for r in records(raw,('game_id','season','week','game_type','home_team','away_team','home_score','away_score')):
        if r['season'] not in ('2025','2026') or r['game_type']!='REG':
            continue
        y,w=int(r['season']),int(r['week'])
        if not 1<=w<=base.MAX_WEEK[y]:
            continue
        if base.num(r['home_score']) is None or base.num(r['away_score']) is None:
            continue
        g,a,h=r['game_id'],r['away_team'],r['home_team']
        if not g or not a or not h or a==h or g in by_game:
            raise ValueError('Invalid schedule identity')
        by_game[g]=(y,w,a,h)
        for t,o in ((a,h),(h,a)):
            if w in by_team[y,t]: raise ValueError('Duplicate scheduled team week')
            by_team[y,t][w]=(g,o)
    return by_game,by_team


def crosswalk(raw):
    pfr=defaultdict(set); gsis=defaultdict(set)
    for r in records(raw,('gsis_id','pfr_id')):
        a,b=r['gsis_id'],r['pfr_id']
        if not a or not b or a in ('NA','null') or b in ('NA','null'):
            continue
        pfr[b].add(a); gsis[a].add(b)
    return {b:next(iter(a)) for b,a in pfr.items()
            if len(a)==1 and len(gsis[next(iter(a))])==1}


def stat_index(raw,year,calendar_by_game):
    rows=records(raw,('game_id','season','week','season_type','team','opponent_team','player_id','position',
                      'carries','targets','rushing_yards','receiving_yards','attempts','sacks_suffered'))
    out={}; skip=Counter()
    for r in rows:
        if r['season_type']!='REG' or r['season']!=str(year) or not 1<=int(r['week'])<=base.MAX_WEEK[year]:
            continue
        g,t,o,p=r['game_id'],r['team'],r['opponent_team'],r['player_id']
        w=int(r['week'])
        if calendar_by_game.get(g) not in ((year,w,t,o),(year,w,o,t)) or not p:
            skip['unmatched_schedule_or_identity']+=1;continue
        k=(g,t,p)
        if k in out: raise ValueError('Duplicate player game')
        fields=('carries','targets','rushing_yards','receiving_yards','attempts','sacks_suffered')
        out[k]=dict(year=year,week=w,game=g,team=t,opp=o,id=p,position=r['position'],
                    **{f:base.num(r[f],integer=True,nonnegative=f not in ('rushing_yards','receiving_yards')) for f in fields})
    return out,dict(skip)


def join_snaps(raw,year,by_game,ids,stats):
    out={};skip=Counter()
    for r in records(raw,('game_id','season','week','game_type','team','opponent','pfr_player_id','offense_snaps')):
        if r['season']!=str(year) or r['game_type']!='REG' or not 1<=int(r['week'])<=base.MAX_WEEK[year]:
            continue
        g,t,o=r['game_id'],r['team'],r['opponent'];w=int(r['week'])
        if by_game.get(g) not in ((year,w,t,o),(year,w,o,t)):
            skip['schedule_mismatch']+=1;continue
        pid=ids.get(r['pfr_player_id'])
        if pid is None: skip['unmapped_id']+=1;continue
        k=(g,t,pid)
        if k in out: raise ValueError('Duplicate snap identity')
        snap=base.num(r['offense_snaps'],integer=True,nonnegative=True)
        if snap is None: skip['missing_snap']+=1;continue
        s=stats.get(k)
        if s is None: skip['no_stat_row']+=1;continue
        if s['position'] not in ('QB','RB','WR','TE'): continue
        out[k]=dict(s,snaps=snap)
    return out,dict(skip)


def workload_pairs(joined,by_team):
    pairs=[];skip=Counter()
    for (g,t,p),r in joined.items():
        if r['position']=='QB' or r['snaps']<=0: continue
        weeks=sorted(w for w in by_team[r['year'],t] if w<r['week'])[-4:]
        if len(weeks)!=4: skip['short_history']+=1;continue
        hist=[joined.get((by_team[r['year'],t][w][0],t,p)) for w in weeks]
        if any(x is None or x['position']!=r['position'] or x['snaps']<=0 for x in hist):
            skip['missing_or_zero_prior_snap']+=1;continue
        s4=mean(x['snaps'] for x in hist);s2=mean(x['snaps'] for x in hist[-2:])
        for m,(v,y) in base.METRICS.items():
            if any(x[v] is None or x[y] is None for x in hist+[r]):
                skip['missing_stat']+=1;continue
            n=sum(x[v] for x in hist); yards=sum(x[y] for x in hist)
            if n<4:skip['low_prior_volume']+=1;continue
            if any(x[v]>x['snaps'] for x in hist+[r]):
                skip['opportunity_exceeds_snaps']+=1;continue
            pairs.append(dict(year=r['year'],week=r['week'],game=g,team=t,id=p,position=r['position'],metric=m,
                history=[x['game'] for x in hist],actual_snaps=r['snaps'],actual_n=r[v],actual_yards=r[y],
                s4=s4,s2=s2,prior_n=n,prior_yards=yards))
    return pairs,dict(skip)


def workload_review(rows):
    result={}
    for metric in base.METRICS:
        train=[r for r in rows if r['metric']==metric and r['year']==2025]
        test=[r for r in rows if r['metric']==metric and r['year']==2026]
        if len(train)<100 or len(test)<50:raise ValueError('Insufficient workload support')
        def volume(r,k):return r['prior_n']/4*((1-k)+k*r['s2']/r['s4'])
        def loss(g,k):return mean(abs(r['actual_n']-volume(r,k)) for r in g)
        losses=[loss(train,k) for k in GRID]
        fit=next(k for k,v in zip(GRID,losses) if v<=min(losses)+1e-12)
        def summarize(g):
            if not g:return None
            def yard(k):return mean(abs(r['actual_yards']-volume(r,k)*r['prior_yards']/r['prior_n']) for r in g)
            return dict(n=len(g),players=len({r['id'] for r in g}),games=len({r['game'] for r in g}),
                volume_baseline=loss(g,0),volume_adjusted=loss(g,fit),yards_baseline=yard(0),yards_adjusted=yard(fit),
                snap_baseline=mean(abs(r['actual_snaps']-r['s4']) for r in g),
                snap_adjusted=mean(abs(r['actual_snaps']-((1-fit)*r['s4']+fit*r['s2'])) for r in g))
        result[metric]=dict(train_n=len(train),train_mae=losses,fit=fit,evaluation=summarize(test),
           by_position={p:summarize([r for r in test if r['position']==p]) for p in ('RB','WR','TE')},
           by_week={str(w):summarize([r for r in test if r['week']==w]) for w in sorted({r['week'] for r in test})})
    return result


def pressure_rows(raw,year,by_game,ids,stats):
    out={};skip=Counter()
    for r in records(raw,('game_id','season','week','game_type','team','opponent','pfr_player_id',
                          'times_pressured','times_sacked','times_pressured_pct')):
        if r['season']!=str(year) or r['game_type']!='REG' or not 1<=int(r['week'])<=base.MAX_WEEK[year]:
            continue
        g,t,o=r['game_id'],r['team'],r['opponent'];w=int(r['week'])
        p=ids.get(r['pfr_player_id']);k=(g,t,p)
        if by_game.get(g) not in ((year,w,t,o),(year,w,o,t)) or p is None:
            skip['schedule_or_id_mismatch']+=1;continue
        s=stats.get(k)
        if not s or s['position']!='QB':
            skip['no_qb_stat_match']+=1;continue
        n,sack=s['attempts'],s['sacks_suffered']
        v=base.num(r['times_pressured'],integer=True,nonnegative=True)
        ps=base.num(r['times_sacked'],integer=True,nonnegative=True)
        reported=base.num(r['times_pressured_pct'])
        if None in (n,sack,v,ps) or n+sack<=0 or sack!=ps or v>n+sack:
            skip['missing_or_incoherent_counts']+=1;continue
        if k in out:raise ValueError('Duplicate QB pressure record')
        out[k]=dict(s,pressures=v,den=n+sack,reported=reported)
    return out,dict(skip)


def pressure_review(joined,stats,by_team):
    # Aggregate only team games where every QB with a pass attempt or sack
    # is matched. Non-QB passers excluded explicitly from this QB-only proxy.
    required=defaultdict(set)
    for k,s in stats.items():
        if s['position']=='QB' and (s['attempts'] or 0)+(s['sacks_suffered'] or 0)>0:
            required[k[:2]].add(k)
    team={}
    for k,keys in required.items():
        if all(x in joined for x in keys):
            team[k]=(sum(joined[x]['pressures'] for x in keys),sum(joined[x]['den'] for x in keys))
    pairs=[];skip=Counter()
    for (g,t,p),r in joined.items():
        y,w,o=r['year'],r['week'],r['opp']
        own=sorted(i for i in by_team[y,t] if i<w)[-4:]
        opp=sorted(i for i in by_team[y,o] if i<w)[-4:]
        if len(own)!=4 or len(opp)!=4:skip['short_history']+=1;continue
        a=[joined.get((by_team[y,t][i][0],t,p)) for i in own]
        b=[team.get(by_team[y,o][i]) for i in opp]
        if any(x is None for x in a+b):skip['incomplete_qb_or_opponent_history']+=1;continue
        own_rate=sum(x['pressures'] for x in a)/sum(x['den'] for x in a)
        opp_rate=sum(x[0] for x in b)/sum(x[1] for x in b)
        pairs.append(dict(year=y,week=w,game=g,team=t,id=p,actual=r['pressures']/r['den'],
                          own=own_rate,opponent=opp_rate,den=r['den']))
    train=[x for x in pairs if x['year']==2025];test=[x for x in pairs if x['year']==2026]
    def loss(g,k):return mean(abs(x['actual']-((1-k)*x['own']+k*x['opponent'])) for x in g)
    result=dict(joined=len(joined),complete_qb_team_games=len(team),train_n=len(train),test_n=len(test),excluded=dict(skip))
    if len(train)>=50 and len(test)>=20:
        losses=[loss(train,k) for k in GRID];fit=next(k for k,v in zip(GRID,losses) if v<=min(losses)+1e-12)
        result.update(fit=fit,train_mae=losses,baseline=loss(test,0),adjusted=loss(test,fit),
          week={str(w):dict(n=len(g),baseline=loss(g,0),adjusted=loss(g,fit))
                for w in sorted({x['week'] for x in test}) for g in [[x for x in test if x['week']==w]]})
    else: result['status']='insufficient_support'
    for y in base.YEARS:
        vals=[(x['reported'],x['pressures']/x['den']) for x in joined.values()
              if x['year']==y and x['reported'] is not None]
        result[str(y)]=dict(n=len(vals),
            raw_fraction_mae=mean(abs(a-b) for a,b in vals) if vals else None,
            percent_scaled_mae=mean(abs(a/100-b) for a,b in vals) if vals else None)
    return result,pairs


def main(output):
    output.mkdir(parents=True,exist_ok=True)
    base.SOURCES.update(EXTRA)
    raw={};metadata={};errors={}
    for name in base.SOURCES:
        try:
            raw[name],metadata[name]=base.download(name)
            (output/(name+'.csv')).write_bytes(raw[name])
        except Exception as exc:errors[name]=str(exc)
    summary=dict(research_only=True,provenance=metadata,errors=errors)
    if not errors:
        try:
            games,teams=calendar(raw['schedule']);ids=crosswalk(raw['players'])
            stats={};snaps={};pressure={};exclusions={}
            for y in base.YEARS:
                s,e=stat_index(raw[f'player_{y}'],y,games);stats.update(s);exclusions[f'stats_{y}']=e
                s,e=join_snaps(raw[f'snaps_{y}'],y,games,ids,stats);snaps.update(s);exclusions[f'snaps_{y}']=e
                s,e=pressure_rows(raw[f'pressure_{y}'],y,games,ids,stats);pressure.update(s);exclusions[f'pressure_{y}']=e
            pairs,e=workload_pairs(snaps,teams)
            summary.update(schedule_games=len(games),crosswalk=len(ids),matched_snap_rows=len(snaps),workload_pairs=len(pairs),
                           exclusions=exclusions,workload_exclusions=e)
            summary['pressure'],pp=pressure_review(pressure,stats,teams)
            (output/'pressure-pairs.json').write_text(json.dumps(pp,allow_nan=False))
            (output/'workload-pairs.json').write_text(json.dumps(pairs,allow_nan=False))
            summary['workload']=workload_review(pairs)
        except Exception as exc:errors['benchmark']=str(exc)
    (output/'summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False))
    print(json.dumps(summary,indent=2,allow_nan=False))
    if errors:raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args().output)
