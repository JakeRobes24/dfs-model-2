"""Research-only conditional NBA prediction intervals.

Normalized rows must come from separately verified prior-only history. These
intervals do not predict availability, joint outcomes, or tournament ceilings.
"""
import math
from collections import defaultdict
from statistics import mean
import numpy as np

POLICIES=('pooled','band','individual','band_individual')
FLOORS={'minutes':3.,'fd':5.}
THRESHOLDS={'minutes':(20,30),'fd':(20,35)}

def band(metric,forecast):
    a,b=THRESHOLDS[metric]
    return 0 if forecast<a else (1 if forecast<b else 2)

def scale(metric,row,policy):
    if policy not in POLICIES:raise ValueError('Unknown policy')
    return math.hypot(row['sd'],FLOORS[metric]) if 'individual' in policy else 1.

def fit(rows,metric,policy):
    if len(rows)<100:raise ValueError('Insufficient calibration')
    groups=defaultdict(list)
    for r in rows:
        x=r[metric]
        if not all(math.isfinite(x[k]) for k in ('forecast','actual','sd')) or x['sd']<0:raise ValueError('Invalid row')
        e=(x['actual']-x['forecast'])/scale(metric,x,policy)
        groups['all'].append(e)
        if policy in ('band','band_individual'):groups[str(band(metric,x['forecast']))].append(e)
    return {k:{'n':len(v),'q':np.quantile(v,[.1,.9]).tolist()} for k,v in groups.items() if k=='all' or len(v)>=100}

def interval(row,metric,policy,params):
    x=row[metric]
    if not all(math.isfinite(x[k]) for k in ('forecast','sd')) or x['sd']<0:raise ValueError('Invalid forecast')
    k=str(band(metric,x['forecast'])) if policy in ('band','band_individual') else 'all'
    q=params.get(k,params['all'])['q'];s=scale(metric,x,policy)
    lo,hi=(x['forecast']+s*v for v in q)
    if not math.isfinite(lo) or not math.isfinite(hi) or lo>hi:raise ValueError('Invalid interval')
    if metric=='minutes':lo=max(0,lo);hi=max(lo,hi)
    return lo,hi

def measure(actual,lo,hi):
    if not all(math.isfinite(x) for x in (actual,lo,hi)) or lo>hi:raise ValueError('Invalid interval')
    return dict(coverage=float(lo<=actual<=hi),width=hi-lo,interval_score=hi-lo+10*max(lo-actual,0)+10*max(actual-hi,0),upper_loss=.9*max(actual-hi,0)+.1*max(hi-actual,0),upper_exceed=float(actual>hi))

def summarize(rows):
    if not rows:return {'n':0}
    days=defaultdict(list)
    for r in rows:days[r['day']].append(r)
    keys=('coverage','width','interval_score','upper_loss','upper_exceed')
    return dict(n=len(rows),dates=len(days),pooled={k:mean(r[k] for r in rows) for k in keys},equal_date={k:mean(mean(r[k] for r in g) for g in days.values()) for k in keys})

def evaluate(train,test):
    if min(len(train),len(test))<100 or max(r['day'] for r in train)>=min(r['day'] for r in test):raise ValueError('Insufficient chronological support')
    out={};evidence=[]
    for metric in FLOORS:
        out[metric]={}
        median=float(np.median([r[metric]['sd'] for r in train]))
        for policy in POLICIES:
            params=fit(train,metric,policy);paired=[]
            for r in test:
                x=r[metric];lo,hi=interval(r,metric,policy,params)
                paired.append(dict(day=r['day'],game=r['game'],team=r['team'],id=r['id'],metric=metric,policy=policy,forecast=x['forecast'],actual=x['actual'],sd=x['sd'],lo=lo,hi=hi,**measure(x['actual'],lo,hi)))
            out[metric][policy]=dict(params=params,all=summarize(paired),low_vol=summarize([r for r in paired if r['sd']<median]),high_vol=summarize([r for r in paired if r['sd']>=median]),train_sd_median=median)
            evidence+=paired
    return out,evidence
