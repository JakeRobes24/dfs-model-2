"""Research-only bounded minutes allocation for a supplied absence scenario.

An absence must be established separately. No missing record is interpreted as
inactive, and no output is a verified injury forecast or live scoring update.
"""
from collections import defaultdict
from statistics import mean
from math import isfinite

GRID=(0,.25,.5,.75,1)

def allocate(amount, baseline, weights, cap=48):
    """Bound additions by available headroom; return unallocated residual."""
    if not isfinite(cap) or cap<=0 or amount<0 or any(not isfinite(x) or x<0 for x in [amount,*baseline.values(),*weights.values()]):
        raise ValueError('Invalid allocation')
    result=dict.fromkeys(baseline,0.); left=amount
    active={k for k in baseline if weights.get(k,0)>0 and baseline[k]<cap}
    while left>1e-9 and active:
        denom=sum(weights[k] for k in active)
        take={k:min(cap-baseline[k]-result[k],left*weights[k]/denom) for k in sorted(active)}
        if sum(take.values())<1e-9:break
        for k,v in take.items():result[k]+=v
        left-=sum(take.values())
        active={k for k in active if baseline[k]+result[k]<cap-1e-9}
    return result,max(0,left)

def metrics(rows,kind,w):
    if not rows:return {'n':0}
    by=defaultdict(list)
    for r in rows:
        m=r['baseline']+w*r[kind]
        by[r['day']].append((abs(m-r['actual_minutes']),abs(m*r['rate']-r['actual_fd'])))
    flat=[x for a in by.values() for x in a]
    return dict(n=len(flat),dates=len(by),games=len({r['game'] for r in rows}),
        minutes_mae=mean(x[0] for x in flat),fd_mae=mean(x[1] for x in flat),
        equal_date_minutes_mae=mean(mean(x[0] for x in a) for a in by.values()),
        equal_date_fd_mae=mean(mean(x[1] for x in a) for a in by.values()))

def evaluate(train,test):
    if min(len(train),len(test))<30 or max(r['day'] for r in train)>=min(r['day'] for r in test):
        raise ValueError('Insufficient chronological support')
    fit={k:min(GRID,key=lambda w:(metrics(train,k,w)['equal_date_minutes_mae'],w))
         for k in ('proportional','position')}
    def report(g):
        return dict(baseline=metrics(g,'proportional',0),
                    **{k:metrics(g,k,w) for k,w in fit.items()})
    return dict(weights=fit,train=report(train),test=report(test),
        test_under25=report([r for r in test if r['baseline']<25]),
        test_25plus=report([r for r in test if r['baseline']>=25]))
