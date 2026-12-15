"""Research-only NFL red-zone target allocation on reconciled historical inputs."""
from collections import defaultdict
from math import isfinite
from statistics import mean

GRID=(0,.25,.5,.75,1)
POSITIONS=('RB','WR','TE')

def predict(row,weight):
    if not isfinite(weight) or not 0<=weight<=1:raise ValueError('Invalid blend')
    a,b=row['personal'],row['team_budget']
    if not all(isfinite(x) and x>=0 for x in (a,b)):raise ValueError('Invalid forecast')
    return (1-weight)*a+weight*b

def metrics(rows,weight):
    if not rows:return {'n':0}
    by=defaultdict(list);errors=[];bias=[]
    for r in rows:
        actual=r['actual_rz']
        if not isfinite(actual) or actual<0 or actual!=int(actual):raise ValueError('Invalid target count')
        e=predict(r,weight)-actual
        by[r['week']].append(abs(e));errors.append(abs(e));bias.append(e)
    return dict(n=len(rows),games=len({r['game'] for r in rows}),weeks=len(by),mae=mean(errors),equal_week_mae=mean(mean(v) for v in by.values()),bias=mean(bias))

def evaluate(rows):
    train=[r for r in rows if r['season']==2025];test=[r for r in rows if r['season']==2026]
    if len(train)<100 or len(test)<50:raise ValueError('Insufficient chronological support')
    w=min(GRID,key=lambda w:(metrics(train,w)['equal_week_mae'],w))
    return dict(weight=w,train={str(x):metrics(train,x) for x in GRID},
        test={'control':metrics(test,0),'selected':metrics(test,w),'team_only':metrics(test,1)},
        by_position={p:{'control':metrics([r for r in test if r['position']==p],0),'selected':metrics([r for r in test if r['position']==p],w)} for p in POSITIONS},
        by_week={str(k):{'control':metrics([r for r in test if r['week']==k],0),'selected':metrics([r for r in test if r['week']==k],w)} for k in sorted({r['week'] for r in test})})
