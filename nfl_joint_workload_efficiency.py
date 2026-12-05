"""Retrospective workload/efficiency ablation on archived public NFL data."""
import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
import pandas as pd

YEARS=(2025,2026)
LIMIT={2025:18,2026:11}
POS=('RB','WR','TE')
W=(0,.25,.5,.75,1)
K=(0,5,10,20,40,80,160)
FIELDS={'carries':('rushing_yards','rushing_tds'),'targets':('receiving_yards','receiving_tds','receptions')}
WEIGHTS={'rushing_yards':.1,'receiving_yards':.1,'rushing_tds':6,'receiving_tds':6,'receptions':.5}

def load(root, *, limits=None):
    limits = LIMIT if limits is None else limits
    manifest=json.loads((root/'summary.json').read_text())['provenance']
    expected={'schedule','players',*(f'{p}_{y}' for p in ('player','snaps','pressure') for y in limits)}
    if set(manifest)!=expected:raise ValueError('Missing input manifest')
    for name,m in manifest.items():
        if hashlib.sha256((root/(name+'.csv')).read_bytes()).hexdigest()!=m['sha256']:
            raise ValueError('Source hash mismatch: '+name)
    schedule=pd.read_csv(root/'schedule.csv',low_memory=False)
    schedule=schedule[(schedule.season.isin(limits))&(schedule.game_type=='REG')&schedule.home_score.notna()&schedule.away_score.notna()]
    schedule=schedule[schedule.week<=schedule.season.map(limits)]
    games={};teams={}
    for r in schedule.itertuples():
        if r.game_id in games:raise ValueError('Duplicate schedule game')
        games[r.game_id]=(r.season,r.week,r.away_team,r.home_team)
        for t,o in ((r.away_team,r.home_team),(r.home_team,r.away_team)):
            k=(r.season,t,r.week)
            if k in teams:raise ValueError('Duplicate team week')
            teams[k]=(r.game_id,o)
    columns=['game_id','team','opponent_team','season','week','season_type','player_id','position','carries','targets','rushing_yards','receiving_yards','receptions','rushing_tds','receiving_tds']
    stats=pd.concat([pd.read_csv(root/f'player_{y}.csv',usecols=columns) for y in limits],ignore_index=True)
    stats=stats[(stats.season_type=='REG')&(stats.week<=stats.season.map(limits))]
    exact=[teams.get((r.season,r.team,r.week))==(r.game_id,r.opponent_team) for r in stats.itertuples()]
    unmatched=int(len(stats)-sum(exact));stats=stats[exact]
    if stats.duplicated(['game_id','team','player_id']).any():raise ValueError('Duplicate player game')
    if stats[['carries','targets']].isna().any().any() or (stats[['carries','targets']]<0).any().any():raise ValueError('Unknown team count component')
    totals=stats.groupby(['game_id','team'])[['carries','targets']].sum().to_dict('index')
    ids=pd.read_csv(root/'players.csv',usecols=['gsis_id','pfr_id']).dropna().drop_duplicates()
    ids=ids[~ids.gsis_id.duplicated(False)&~ids.pfr_id.duplicated(False)]
    snaps=pd.concat([pd.read_csv(root/f'snaps_{y}.csv',usecols=['game_id','team','opponent','season','week','game_type','pfr_player_id','offense_snaps','offense_pct']) for y in limits],ignore_index=True)
    snaps=snaps[(snaps.game_type=='REG')&(snaps.week<=snaps.season.map(limits))]
    snaps=snaps[[teams.get((r.season,r.team,r.week))==(r.game_id,r.opponent) for r in snaps.itertuples()]]
    snaps=snaps.merge(ids,left_on='pfr_player_id',right_on='pfr_id',validate='many_to_one').rename(columns={'gsis_id':'player_id'})
    if snaps.duplicated(['game_id','team','player_id']).any():raise ValueError('Duplicate snap player game')
    subset=stats[stats.position.isin(POS)].merge(snaps[['game_id','team','player_id','offense_snaps','offense_pct']],on=['game_id','team','player_id'],validate='one_to_one')
    by={(r.game_id,r.team,r.player_id):r for r in subset.itertuples()}
    return manifest,teams,totals,by,dict(schedule_games=len(games),unmatched_stat_rows=unmatched,team_totals=len(totals),matched_skill_rows=len(by))

def make_pairs(teams,totals,by,minimum, *, include_snap_history=False):
    if minimum not in (0,4):raise ValueError('Use broad (0) or restricted (4) prior support')
    exclusions=Counter();out=[]
    for (g,t,p),r in by.items():
        if r.offense_snaps<=0:exclusions['zero_target_snap']+=1;continue
        own=sorted(w for y,tm,w in teams if y==r.season and tm==t and w<r.week)[-4:]
        opp=sorted(w for y,tm,w in teams if y==r.season and tm==r.opponent_team and w<r.week)[-4:]
        if len(own)!=4 or len(opp)!=4:exclusions['short_team_history']+=1;continue
        hist=[by.get((teams[r.season,t,w][0],t,p)) for w in own]
        if any(x is None or x.position!=r.position or x.offense_snaps<=0 for x in hist):exclusions['missing_player_history']+=1;continue
        a=[totals.get((teams[r.season,t,w][0],t)) for w in own]
        b=[totals.get(teams[r.season,r.opponent_team,w]) for w in opp]
        if any(x is None for x in a+b):exclusions['missing_team_total']+=1;continue
        for m,fs in FIELDS.items():
            yard=fs[0]
            v=np.array([getattr(x,m) for x in hist]);y=np.array([getattr(x,yard) for x in hist]);s=np.array([x.offense_snaps for x in hist]);tm=np.array([x[m] for x in a]);ot=np.array([x[m] for x in b]);actual=getattr(r,m);actual_y=getattr(r,yard)
            if not all(np.isfinite(x).all() for x in (v,y,s,tm,ot,[actual,actual_y])) or (tm<=0).any() or (v>tm).any() or (v>s).any() or actual>r.offense_snaps:exclusions['invalid_component']+=1;continue
            if v.sum()<minimum:exclusions['low_prior_volume']+=1;continue
            row = dict(season=r.season,week=r.week,game=g,team=t,id=p,position=r.position,metric=m,actual=float(actual),actual_yards=float(actual_y),baseline=float(v.mean()),share4=float(v.sum()/tm.sum()),share2=float(v[-2:].sum()/tm[-2:].sum()),team4=float(tm.mean()),opp4=float(ot.mean()))
            if include_snap_history:
                shares = np.array([game.offense_pct for game in hist], dtype=float)
                if not (np.isfinite(shares).all() and ((shares > 0) & (shares <= 1)).all()):
                    exclusions['invalid_prior_snap_share'] += 1
                    continue
                old_share, recent_share = shares[:2].mean(), shares[2:].mean()
                change = recent_share - old_share
                persistent = (abs(change) >= .08 and
                              ((shares[2:] > old_share).all() or (shares[2:] < old_share).all()))
                row.update(snap4=float(shares.mean()), snap2=float(recent_share),
                           persistent_snap_shift=bool(persistent))
            out.append(row)
    return pd.DataFrame(out),dict(exclusions)

def build(root,minimum=0, *, limits=None):
    limits = LIMIT if limits is None else limits
    manifest,teams,totals,by,coverage=load(root, limits=limits)
    pairs,exclusions=make_pairs(teams,totals,by,minimum)
    pool={}
    for r in by.values():
        if r.offense_snaps<=0:continue
        for m,fs in FIELDS.items():
            n=getattr(r,m);values=[getattr(r,f) for f in fs]
            if not np.isfinite([n,*values]).all() or n<0:continue
            if n==0 and any(values):continue
            for f,v in zip(fs,values):
                key=(r.season,r.week,r.position,m,f)
                a=pool.setdefault(key,{});old=a.get(r.player_id,(0,0));a[r.player_id]=(old[0]+n,old[1]+v)
    cum={}
    for year in limits:
        for pos in POS:
            for m,fs in FIELDS.items():
                for f in fs:
                    total_n=total_y=0;own={}
                    for week in range(1,limits[year]+1):
                        cum[year,week,pos,m,f]=(total_n,total_y,own.copy())
                        for pid,(n,v) in pool.get((year,week,pos,m,f),{}).items():
                            total_n+=n;total_y+=v;a,b=own.get(pid,(0,0));own[pid]=(a+n,b+v)
    rows=[];rejected=0
    for r in pairs.itertuples(index=False):
        now=by[r.game,r.team,r.id];fs=FIELDS[r.metric]
        weeks=sorted(w for y,t,w in teams if y==r.season and t==r.team and w<r.week)[-4:]
        hist=[by[teams[r.season,r.team,w][0],r.team,r.id] for w in weeks]
        n=sum(getattr(x,r.metric) for x in hist)
        row=r._asdict();row['prior_n']=n;valid=True
        for f in fs:
            vals=[getattr(x,f) for x in hist];actual=getattr(now,f)
            if not np.isfinite([*vals,actual]).all():valid=False;break
            if f=='receptions' and any(getattr(x,f)>getattr(x,'targets') for x in [*hist,now]):valid=False;break
            if f.endswith('_tds') and any(getattr(x,f)>getattr(x,r.metric) for x in [*hist,now]):valid=False;break
            if any(getattr(x,r.metric)==0 and getattr(x,f)!=0 for x in [*hist,now]):valid=False;break
            pn,py,own=cum[r.season,r.week,r.position,r.metric,f];a,b=own.get(r.id,(0,0));pn-=a;py-=b
            if pn<=0:valid=False;break
            row.update({f+'_prior':sum(vals)/n if n>0 else 0.,f+'_pool':py/pn,f+'_actual':actual})
        if valid:rows.append(row)
        else:rejected+=1
    return pd.DataFrame(rows),dict(coverage,initial_pairs=len(pairs),excluded_component_rows=rejected),{k:v['sha256'] for k,v in manifest.items()}

def mae(actual,forecast):return float(np.abs(actual-forecast).mean())
def volume(x,k,l):return ((1-k)*x.share4+k*x.share2)*((1-l)*x.team4+l*x.opp4)
def rate(x,f,k):
    if k==0:return x[f+'_prior']
    return (x.prior_n*x[f+'_prior']+k*x[f+'_pool'])/(x.prior_n+k)

def fit_volume(train):
    return min(((k,l) for k in W for l in W),
               key=lambda z:(round(mae(train.actual,volume(train,*z)),12),z))

def fit_efficiency(train, fields):
    return {f:min(K,key=lambda z:(round(mae(train[f+'_actual'],train.baseline*rate(train,f,z)),12),z)) for f in fields}

def evaluate(df):
    result={};forecasts=[]
    methods=('baseline','volume_only','efficiency_only','both')
    for m,fs in FIELDS.items():
        train=df[(df.metric==m)&(df.season==2025)];test=df[(df.metric==m)&(df.season==2026)].copy()
        if len(train)<100 or len(test)<50:raise ValueError('Insufficient support')
        k,l=fit_volume(train)
        strengths=fit_efficiency(train,fs)
        for method in methods:
            v=volume(test,k,l) if method in ('volume_only','both') else test.baseline
            test[method+'_volume']=v;test[method+'_points']=0.
            for f in fs:
                pred=v*rate(test,f,strengths[f] if method in ('efficiency_only','both') else 0)
                test[method+'_'+f]=pred;test[method+'_points']+=WEIGHTS[f]*pred
        test['actual_points']=sum(WEIGHTS[f]*test[f+'_actual'] for f in fs)
        def summary(d):
            return {'n':len(d),'players':int(d.id.nunique()),'games':int(d.game.nunique()),'methods':{method:{'volume_mae':mae(d.actual,d[method+'_volume']),'point_mae':mae(d.actual_points,d[method+'_points']),**{f+'_mae':mae(d[f+'_actual'],d[method+'_'+f]) for f in fs}} for method in methods}} if len(d) else None
        result[m]=dict(train_n=len(train),fit_volume=[k,l],fit_efficiency=strengths,test=summary(test),by_week={str(w):summary(test[test.week==w]) for w in sorted(test.week.unique())},by_position={p:summary(test[test.position==p]) for p in POS})
        forecasts.append(test[['season','week','game','team','id','position','metric','actual_points',*[m+'_points' for m in methods]]])
    a,b=forecasts;keys=['season','week','game','team','id','position'];both=a.merge(b,on=keys,suffixes=('_rush','_rec'),validate='one_to_one')
    def combined(d):
        actual=d.actual_points_rush+d.actual_points_rec
        return dict(n=len(d),players=int(d.id.nunique()),games=int(d.game.nunique()),methods={m:mae(actual,d[m+'_points_rush']+d[m+'_points_rec']) for m in methods}) if len(d) else None
    return dict(channels=result,common_support=combined(both),common_by_week={str(w):combined(both[both.week==w]) for w in sorted(both.week.unique())},common_by_position={p:combined(both[both.position==p]) for p in POS})

def main(root,minimum=0):
    df,c,h=build(root,minimum)
    return dict(research_only=True,coverage=c,hashes=h,matched_rows=len(df),result=evaluate(df),warning='Retrospective conditional participation; only rushing/receiving yards, TDs, half-PPR receptions; excludes fumbles, conversions and other scoring; same previously studied 2026 period.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('--minimum',type=int,choices=(0,4),default=0)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=main(args.root,args.minimum)
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False))
    print(json.dumps(dict(rows=result['matched_rows'],common_support=result['result']['common_support']),indent=2))
