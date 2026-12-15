"""Research-only season-scale NBA joint outcome replay; conditional on playing."""
from collections import defaultdict
from itertools import combinations
from math import sqrt
from statistics import mean
import numpy as np
from scipy.special import ndtr
from joint_game_covariance import game_correlation,subset_moments


def band(f):return 0 if f<20 else 1 if f<35 else 2


def fit_marginals(rows):
    groups=defaultdict(list)
    for r in rows:
        x=r['fd']; e=x['actual']-x['forecast']
        if not np.isfinite(e):raise ValueError('Invalid residual')
        groups['all'].append(e);groups[band(x['forecast'])].append(e)
    if len(groups['all'])<100:raise ValueError('Insufficient reference')
    return {k:(float(np.mean(v)),float(np.std(v))) for k,v in groups.items() if len(v)>=100 and np.std(v)>0}


def marginal(r,fit):
    f=r['fd']['forecast']; b,s=fit.get(band(f),fit['all']);return f+b,s


def game_groups(rows):
    g=defaultdict(list);seen=set()
    for r in rows:
        key=(r['game'],r['team'],r['id'])
        if key in seen:raise ValueError('Duplicate game/player')
        seen.add(key);g[r['game']].append(r)
    if any(len({r['team'] for r in rs})>2 or len({r['day'] for r in rs})!=1 for rs in g.values()):raise ValueError('Invalid game scope')
    return g


def fit_correlations(rows,fit):
    groups=defaultdict(list)
    for g,rs in game_groups(rows).items():
        for a,b in combinations(rs,2):
            ma,sa=marginal(a,fit);mb,sb=marginal(b,fit)
            # Symmetric moments: no arbitrary player ordering effect.
            x=(a['fd']['actual']-ma)/sa;y=(b['fd']['actual']-mb)/sb
            groups['same' if a['team']==b['team'] else 'opponent'].append((g,x,y))
    out={}
    for k,rs in groups.items():
        counts=defaultdict(int)
        for g,x,y in rs:counts[g]+=1
        if len(counts)<30:continue
        w=np.array([1/counts[g] for g,x,y in rs]);w/=w.sum()
        x=np.array([x for g,x,y in rs]);y=np.array([y for g,x,y in rs]);c=float(w@(x+y)/2)
        var=float(w@((x-c)**2+(y-c)**2)/2)
        rho=float(w@((x-c)*(y-c))/var) if var>0 else 0.
        out[k]={'games':len(counts),'pairs':len(rs),'raw':rho,'rho':float(np.clip(rho,-.99,.99)*len(counts)/(len(counts)+50))}
    return out


def scores(y,m,s):
    if not np.isfinite([y,m,s]).all() or s<=0:raise ValueError('Invalid normal forecast')
    z=(y-m)/s;q=1.2815515655446004;lo=m-q*s;hi=m+q*s
    return dict(crps=float(s*(z*(2*ndtr(z)-1)+2*np.exp(-z*z/2)/sqrt(2*np.pi)-1/sqrt(np.pi))),coverage=float(lo<=y<=hi),width=hi-lo,interval_score=hi-lo+10*max(lo-y,0)+10*max(y-hi,0),upper_loss=.9*max(y-hi,0)+.1*max(hi-y,0))


def evaluate(reference,calibration,test):
    if not (max(r['day'] for r in reference)<min(r['day'] for r in calibration) and max(r['day'] for r in calibration)<min(r['day'] for r in test)):raise ValueError('Chronology violation')
    fit=fit_marginals(reference);corr=fit_correlations(calibration,fit);evidence=[];contractions=[]
    for game,rs in sorted(game_groups(test).items()):
        mu,sd=map(np.array,zip(*(marginal(r,fit) for r in rs)));n=len(rs)
        edges=[(i,j,corr.get('same' if rs[i]['team']==rs[j]['team'] else 'opponent',{}).get('rho',0.)) for i,j in combinations(range(n),2)]
        mat,contract=game_correlation(n,edges);contractions.append(contract)
        ordered=sorted(range(n),key=lambda i:(-rs[i]['fd']['forecast'],rs[i]['id']))
        groups=[('all_supported',ordered)]
        if n>=4:groups.append(('top4_game',ordered[:4]))
        for team in sorted({r['team'] for r in rs}):
            ids=[i for i in ordered if rs[i]['team']==team]
            if len(ids)>=4:groups.append(('top4_team',ids[:4]))
        for name,ix in groups:
            y=sum(rs[i]['fd']['actual'] for i in ix);base=subset_moments(mu,sd,np.eye(n),ix);joint=subset_moments(mu,sd,mat,ix)
            evidence.append(dict(game=game,day=rs[0]['day'],group=name,n=len(ix),actual=y,mean=base[0],independent_sd=base[1],joint_sd=joint[1],independent=scores(y,*base),joint=scores(y,*joint)))
    summary={}
    for group in sorted({r['group'] for r in evidence}):
        rows=[r for r in evidence if r['group']==group];by=defaultdict(list)
        for r in rows:by[r['game']].append(r)
        metrics={p:{k:mean(mean(r[p][k] for r in g) for g in by.values()) for k in rows[0][p]} for p in ('independent','joint')}
        delta=np.array([mean(r['joint']['crps']-r['independent']['crps'] for r in g) for g in by.values()]);rng=np.random.default_rng(20261130);boot=delta[rng.integers(0,len(delta),(2000,len(delta)))].mean(axis=1)
        summary[group]=dict(n=len(rows),games=len(by),metrics=metrics,crps_delta_ci=np.quantile(boot,[.025,.975]).tolist())
    return dict(reference_n=len(reference),calibration_n=len(calibration),test_n=len(test),games=len(contractions),contractions=sum(c<1 for c in contractions),min_multiplier=min(contractions),marginals=fit,correlations=corr,summary=summary),evidence
