"""Research replay of team red-zone/tempo and compact weekly efficiency rows."""
import argparse
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path
from statistics import mean

from nfl_receiving_efficiency_transfer import assert_match

GRID = (0,.25,.5,.75,1)
BACK_GRID = (0,5,10,20,40,80)
SPECS = {
    'red_zone_trips': ('rzTrips',None,True),
    'red_zone_plays': ('rzPlays',None,True),
    'red_zone_td_rate': ('rzTdTrips','rzTrips',True),
    'red_zone_pass_rate': ('rzPassPlays','rzPlays',False),
    'neutral_seconds_per_play': ('neutralSeconds','neutralGaps',False),
    'pass_rate': ('passPlays','plays',True),
    'proe': ('proePassPlays','proePlays',False),
}
FIELDS = ('plays','passPlays','proePlays','proePassPlays','proeXpassSum',
          'rzTrips','rzPlays','rzPassPlays','rzRushPlays','rzTdTrips',
          'neutralSeconds','neutralGaps','pointsScored')


def rate(rows, metric):
    num,den,_=SPECS[metric]
    if den is None:
        return mean(r[num] for r in rows)
    volume=sum(r[den] for r in rows)
    if not volume:
        return None
    numerator=sum(r[num] for r in rows)
    if metric=='proe':
        numerator-=sum(r['proeXpassSum'] for r in rows)
    return numerator/volume


def team_review(rows):
    lookup,history={},defaultdict(list)
    seen=set()
    for r in rows:
        year,week,team,opp=(r[k] for k in ('season','week','team','opponent'))
        gid=r['game_id']
        k=(gid,team)
        if (type(year) is not int or year not in (2025,2026)
                or type(week) is not int or not 1<=week<=(18 if year==2025 else 11)
                or team==opp or not team or not opp or k in lookup
                or (year,week,team) in seen
                or gid not in (f'{year}_{week:02d}_{team}_{opp}',f'{year}_{week:02d}_{opp}_{team}')
                or any(type(r.get(f)) not in (int,float) or not math.isfinite(r[f]) or r[f]<0 for f in FIELDS)
                or r['passPlays']>r['plays'] or r['rzTdTrips']>r['rzTrips']
                or r['rzPassPlays']+r['rzRushPlays']!=r['rzPlays']
                or r['proePassPlays']>r['proePlays']
                or r['proeXpassSum']>r['proePlays']+.001):
            raise ValueError('Invalid or duplicate team context')
        lookup[k]=r
        seen.add((year,week,team))
        history[year,team].append(r)
    for r in rows:
        if lookup.get((r['game_id'],r['opponent']),{}).get('opponent')!=r['team']:
            raise ValueError('Unpaired team context')
    for group in history.values():
        group.sort(key=lambda r:r['week'])
    out={}
    for m,(_,_,defensive) in SPECS.items():
        details=[]
        for r in rows:
            def prior(team):
                return [x for x in history[r['season'],team] if x['week']<r['week']][-4:]
            own,opp=prior(r['team']),prior(r['opponent'])
            if len(own)!=4 or len(opp)!=4:
                continue
            defense=[lookup[x['game_id'],x['opponent']] for x in opp]
            actual,baseline,opponent=(rate(g,m) for g in ([r],own,defense))
            if None in (actual,baseline,opponent):
                continue
            details.append((r['season'],r['week'],actual,baseline,opponent))
        train=[r for r in details if r[0]==2025]
        test=[r for r in details if r[0]==2026]
        complete=[r for r in test if r[1]<=10]
        if len(train)<20 or len(complete)<10:
            raise ValueError('Insufficient team support')
        def mae(group,k):
            return mean(abs(y-((1-k)*a+k*b)) for _,_,y,a,b in group)
        losses=[mae(train,k) for k in GRID]
        fit=next(k for k,v in zip(GRID,losses) if v<=min(losses)+1e-12)
        out[m]=dict(train_n=len(train),test_n=len(test),fit=fit,train_mae=losses,
                    baseline=mae(test,0),adjusted=mae(test,fit),
                    complete_weeks_baseline=mae(complete,0),
                    complete_weeks_adjusted=mae(complete,fit),
                    interpretation=('opposing offense proxy for allowed rate' if defensive
                        else 'opponent-game environment proxy, not defense-specific'))
    return out


def back_review(rows):
    seen=set()
    for r in rows:
        k=(r['team'],r['player'],r['date'],r['metric'])
        if (k in seen or r['year'] not in (2025,2026) or int(r['date'][:4])!=r['year']
                or r['metric'] not in ('rushing','receiving')
                or not r['player'] or not r['team']
                or any(type(r.get(f)) not in (int,float) or not math.isfinite(r[f])
                       for f in ('prior_n','prior_yards','pooled','actual','actual_n'))
                or r['prior_n']<=0 or r['actual_n']<=0):
            raise ValueError('Invalid compact weekly efficiency row')
        seen.add(k)
    out={}
    for m in ('rushing','receiving'):
        train=[r for r in rows if r['year']==2025 and r['metric']==m]
        test=[r for r in rows if r['year']==2026 and r['metric']==m]
        if len(train)<10 or len(test)<5:
            raise ValueError('Insufficient paired back support')
        def mae(group,k):
            return mean(abs(r['actual']-(r['prior_yards']+k*r['pooled'])/(r['prior_n']+k)) for r in group)
        losses=[mae(train,k) for k in BACK_GRID]
        fit=next(k for k,v in zip(BACK_GRID,losses) if v<=min(losses)+1e-12)
        out[m]=dict(train_n=len(train),test_n=len(test),fit=fit,train_mae=losses,
                    baseline=mae(test,0),adjusted=mae(test,fit),
                    note='Selected paired backs, 2026 Rams only; actual per-opportunity rate, conditional on positive observed volume.')
    return out


def replay(path):
    raw=path.read_bytes()
    if len(raw)>2_000_000:
        raise ValueError('Oversized archive')
    p=json.loads(raw)
    team=team_review(p['team_rows'])
    backs=back_review(p['backs'])
    assert_match(team,p['team_summary'])
    assert_match(backs,p['back_summary'])
    return dict(research_only=True,archive_sha256=hashlib.sha256(raw).hexdigest(),
                archived_results_matched=True,team_summary=team,back_summary=backs,
                warning='Compact back rows do not reconstruct original game history. No scoring promotion.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    print(json.dumps(replay(parser.parse_args().archive),indent=2,allow_nan=False))
