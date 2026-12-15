"""Research-only retrospective injury/practice workload comparison.

Inputs are verified matched historical reports and snap observations. Labels
lack independent pre-lock timestamps. Missing records never imply inactivity.
"""
from collections import Counter
from math import isfinite
from statistics import mean

PRACTICE=('full','limited','none','unknown')
STATUSES=('Questionable','Doubtful','Out','unlabelled')


def review(rows, *, train_year=2025, test_year=2026):
    if train_year>=test_year:raise ValueError('Training must precede evaluation')
    seen=set()
    for r in rows:
        key=(r['season'],r['game'],r['team'],r['id'])
        if key in seen:raise ValueError('Duplicate player game')
        seen.add(key)
        if (r['status'] not in STATUSES or r['practice'] not in PRACTICE or
                r['state'] not in ('positive','zero','missing') or not
                isinstance(r['baseline'],(int,float)) or not isfinite(r['baseline']) or
                not 0<r['baseline']<=1):
            raise ValueError('Invalid matched report')
        a=r['actual']
        if r['state']=='missing':
            if a is not None:raise ValueError('Missing snaps cannot have actual share')
        elif (not isinstance(a,(int,float)) or not isfinite(a) or not 0<=a<=1 or
              (a>0)!=(r['state']=='positive')):
            raise ValueError('Invalid actual snap share')
    coverage={}
    for y in (train_year,test_year):
        coverage[y]={}
        for status in STATUSES:
            g=[r for r in rows if r['season']==y and r['status']==status]
            c=Counter(r['state'] for r in g); n=len(g)
            coverage[y][status]=dict(n=n,states=dict(c),
                lower_positive=c['positive']/n if n else None,
                upper_positive=(c['positive']+c['missing'])/n if n else None)
    tr=[r for r in rows if r['season']==train_year and r['status']=='Questionable' and r['state']=='positive']
    te=[r for r in rows if r['season']==test_year and r['status']=='Questionable' and r['state']=='positive']
    if len(tr)<20 or not te:return dict(coverage=coverage,status='insufficient_support',certified=False)
    pooled=mean(r['actual']-r['baseline'] for r in tr); fits={}
    for k in PRACTICE:
        a=[r for r in tr if r['practice']==k]; n=len(a)
        local=mean(r['actual']-r['baseline'] for r in a) if n>=20 else pooled
        fits[k]=dict(n=n,delta=pooled+(local-pooled)*n/(n+30))
    def metric(g):
        if not g:return dict(n=0)
        def adj(r,d):return min(1,max(0,r['baseline']+d))
        return dict(n=len(g),games=len({r['game'] for r in g}),
            baseline_mae=mean(abs(r['baseline']-r['actual']) for r in g),
            pooled_mae=mean(abs(adj(r,pooled)-r['actual']) for r in g),
            practice_mae=mean(abs(adj(r,fits[r['practice']]['delta'])-r['actual']) for r in g))
    return dict(coverage=coverage,fit_n=len(tr),pooled_delta=pooled,practice_fits=fits,
        evaluation=metric(te),by_practice={k:metric([r for r in te if r['practice']==k]) for k in PRACTICE},
        status='retrospective_only',certified=False)
