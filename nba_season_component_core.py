"""Research-only NBA component rate and shot conversion challenger.

Inputs are normalized, verified prior windows. The complete archive-specific
replay and byte checks are preserved separately. No live scoring integration.
"""
from collections import defaultdict
from statistics import mean
from math import isfinite

WEIGHTS={'points':1.,'rebounds':1.2,'assists':1.5,'steals':3.,'blocks':3.,'turnovers':-1.}
GRID=(0,30,60,120,240)
SHOT_GRID=(0,10,30,60,120)
SPLIT='2026-01-01'

def fit_reference(rows):
    if not rows:raise ValueError('Missing reference sample')
    groups=defaultdict(list)
    for r in rows:
        groups['ALL'].append(r)
        if r['position'] in ('G','F','C'):groups[r['position']].append(r)
    ref={}
    for pos,group in groups.items():
        if pos!='ALL' and len(group)<100:continue
        s={k:sum(r['actual'][k] for r in group) for k in (*WEIGHTS,'opp','m')}
        if s['opp']<=0 or s['m']<=0:raise ValueError('Missing reference denominator')
        ref[pos]=dict(n=len(group),rates={k:s[k]/s['m'] for k in (*WEIGHTS,'opp')},conversion=s['points']/s['opp'])
    return ref

def predict(r,ref,weights,*,factorized=False,shot_weight=0,conversion_weight=0):
    p=r['prior']; m=r['minutes']; pop=ref.get(r['position'],ref['ALL']); rates=pop['rates']
    if (not all(isfinite(p[k]) and p[k]>=0 for k in (*WEIGHTS,'opp','m')) or
        p['m']<=0 or p['opp']<=0 or not isfinite(m) or not 0<=m<=98 or
        set(weights)!=set(WEIGHTS) or any(not isfinite(w) or w<0 for w in [*weights.values(),shot_weight,conversion_weight])):
        raise ValueError('Invalid forecast inputs')
    pred={k:m*(p[k]+weights[k]*rates[k])/(p['m']+weights[k]) for k in WEIGHTS}
    opp=m*(p['opp']+shot_weight*rates['opp'])/(p['m']+shot_weight)
    if factorized:pred['points']=opp*(p['points']+conversion_weight*pop['conversion'])/(p['opp']+conversion_weight)
    return dict(pred,opp=opp)

def date_mae(rows,forecast,key):
    by=defaultdict(list)
    for r in rows:by[r['day']].append(abs(forecast(r)[key]-r['actual'][key]))
    return mean(mean(g) for g in by.values())

def metrics(rows,forecast):
    by=defaultdict(list)
    for r in rows:
        p=forecast(r); actual=r['actual']; err={k:abs(p[k]-actual[k]) for k in (*WEIGHTS,'opp')}
        err['fd']=abs(sum((p[k]-actual[k])*w for k,w in WEIGHTS.items())); by[r['day']].append(err)
    flat=[e for g in by.values() for e in g]
    return dict(n=len(flat),dates=len(by),games=len({r['game'] for r in rows}),mae={k:mean(e[k] for e in flat) for k in (*WEIGHTS,'opp','fd')},equal_date_mae={k:mean(mean(e[k] for e in g) for g in by.values()) for k in (*WEIGHTS,'opp','fd')})

def evaluate(train,test,*,split=SPLIT):
    refrows=[r for r in train if r['day']<split]; tune=[r for r in train if r['day']>=split]
    if min(len(refrows),len(tune),len(test))<100 or max(r['day'] for r in train)>=min(r['day'] for r in test):raise ValueError('Insufficient chronological support')
    ref=fit_reference(refrows); zero=dict.fromkeys(WEIGHTS,0)
    w={k:min(GRID,key=lambda a:(date_mae(tune,lambda r:predict(r,ref,dict(zero,**{k:a})),k),a)) for k in WEIGHTS}
    sw=min(GRID,key=lambda a:(date_mae(tune,lambda r:predict(r,ref,zero,shot_weight=a),'opp'),a))
    cw=min(SHOT_GRID,key=lambda a:(date_mae(tune,lambda r:predict(r,ref,w,factorized=True,shot_weight=sw,conversion_weight=a),'points'),a))
    policies={'baseline':lambda r:predict(r,ref,zero),'direct':lambda r:predict(r,ref,w),'factorized':lambda r:predict(r,ref,w,factorized=True,shot_weight=sw,conversion_weight=cw)}
    groups={'all':test,'under25':[r for r in test if r['minutes']<25],'25plus':[r for r in test if r['minutes']>=25]}
    return dict(reference_n=len(refrows),tune_n=len(tune),reference=ref,weights=w,shot_weight=sw,conversion_weight=cw,tune={k:metrics(tune,v) for k,v in policies.items()},test={g:{k:metrics(rs,v) for k,v in policies.items()} for g,rs in groups.items() if rs})
