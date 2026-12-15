"""Historical opponent rate adjustment; no live scoring or participation model."""
import argparse
import hashlib
import json
from collections import defaultdict
from statistics import mean
from zipfile import ZipFile
import pandas as pd

SPECS={'QB':('attempts','passing_yards',10,40), 'RB':('carries','rushing_yards',0,160)}
GRID=(0,.25,.5,.75,1.)


def predictions(archive):
    with ZipFile(archive) as z:
        manifest=json.loads(z.read('summary.json'))['provenance']
        if z.testzip() or any(hashlib.sha256(z.read(k+'.csv')).hexdigest()!=v['sha256'] for k,v in manifest.items()):
            raise ValueError('Archive integrity failure')
        schedule=pd.read_csv(z.open('schedule.csv'))
        players=pd.concat([pd.read_csv(z.open(f'player_{y}.csv'),usecols=['game_id','season','week','season_type','position','team','opponent_team','player_id','attempts','passing_yards','carries','rushing_yards']) for y in (2025,2026)],ignore_index=True)
    schedule=schedule.loc[schedule.season.isin([2025,2026]) & schedule.game_type.eq('REG') & schedule.home_score.notna() & schedule.away_score.notna() & ((schedule.season==2025)|(schedule.week<=11))]
    if schedule.game_id.duplicated().any():raise ValueError('Duplicate schedule')
    p=players.loc[players.season_type.eq('REG') & players.position.isin(SPECS) & players.game_id.isin(schedule.game_id)].copy()
    if p.duplicated(['game_id','player_id']).any():raise ValueError('Duplicate player game')
    p=p.merge(schedule[['game_id','season','week','home_team','away_team']],on=['game_id','season','week'],validate='many_to_one')
    good=((p.team==p.home_team)&(p.opponent_team==p.away_team))|((p.team==p.away_team)&(p.opponent_team==p.home_team))
    if not good.all():raise ValueError('Player schedule mismatch')
    rows=[]
    for pos,(den,num,min_game,k) in SPECS.items():
        x=p.loc[p.position.eq(pos)].copy()
        x=x.loc[x[den].notna() & x[num].notna() & x[den].ge(0) & ((x[den]>0)|(x[num]==0))]
        by={(r.game_id,r.player_id,r.team):r for r in x.itertuples()}
        allowed=x.groupby(['game_id','opponent_team'])[[den,num]].sum()
        team_games=defaultdict(list)
        for r in schedule.sort_values(['season','week','game_id']).itertuples():
            for team in (r.home_team,r.away_team):team_games[r.season,team].append((r.week,r.game_id))
        for (season,week),g in x.groupby(['season','week']):
            if week<5:continue
            earlier=x.loc[x.season.eq(season)&x.week.lt(week)]
            total_den=earlier[den].sum();total_num=earlier[num].sum()
            own=earlier.groupby('player_id')[[den,num]].sum()
            for r in g.itertuples():
                n=getattr(r,den); y=getattr(r,num)
                if n<=0:continue
                prior=[gid for wk,gid in team_games[season,r.team] if wk<week][-4:]
                opp=[gid for wk,gid in team_games[season,r.opponent_team] if wk<week][-4:]
                if len(prior)!=4 or len(opp)!=4:continue
                hist=[by.get((gid,r.player_id,r.team)) for gid in prior]
                if any(v is None or getattr(v,den)<min_game for v in hist):continue
                count=sum(getattr(v,den) for v in hist); yards=sum(getattr(v,num) for v in hist)
                if count < (40 if pos=='QB' else 20):continue
                if any((gid,r.opponent_team) not in allowed.index for gid in opp):continue
                defense=allowed.loc[[(gid,r.opponent_team) for gid in opp]].sum()
                personal=own.loc[r.player_id]
                peer_den=total_den-personal[den]
                if peer_den<=0 or defense[den]<=0:continue
                peer=(total_num-personal[num])/peer_den
                base=(yards+k*peer)/(count+k)
                delta=defense[num]/defense[den]-peer
                rows.append(dict(season=int(season),week=int(week),game=r.game_id,player=r.player_id,position=pos,actual_yards=float(y),actual_rate=float(y/n),volume=float(count/4),raw_rate=float(yards/count),base_rate=float(base),opponent_delta=float(delta)))
    return rows


def evaluate(rows):
    result={}
    def score(g,rate):
        if not g:return None
        return dict(n=len(g),games=len({r['game'] for r in g}),yard_mae=mean(abs(r['volume']*rate(r)-r['actual_yards']) for r in g),rate_mae=mean(abs(rate(r)-r['actual_rate']) for r in g))
    for pos in SPECS:
        tr=[r for r in rows if r['position']==pos and r['season']==2025]
        te=[r for r in rows if r['position']==pos and r['season']==2026]
        if not tr or not te:continue
        rate=lambda r,w:r['base_rate']+w*r['opponent_delta']
        losses=[score(tr,lambda r:rate(r,w))['yard_mae'] for w in GRID]
        best=min(range(len(GRID)),key=lambda i:losses[i]);weight=GRID[best]
        def compare(g):return dict(raw=score(g,lambda r:r['raw_rate']),pooled=score(g,lambda r:r['base_rate']),adjusted=score(g,lambda r:rate(r,weight)))
        result[pos]=dict(train_n=len(tr),train_mae=losses,weight=weight,test=compare(te),weeks={str(w):compare([r for r in te if r['week']==w]) for w in sorted({r['week'] for r in te})})
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('archive');p.add_argument('--output',required=True);a=p.parse_args()
    rows=predictions(a.archive)
    with open(a.output,'w') as f:json.dump(dict(research_only=True,summary=evaluate(rows),rows=rows),f,indent=2,allow_nan=False)
