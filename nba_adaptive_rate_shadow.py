"""Chronological NBA minutes and production-rate adaptation, research only."""
import argparse, hashlib, json, math
from collections import Counter, defaultdict
from statistics import mean
from zipfile import ZipFile

WEIGHTS={'points':1,'reboundsTotal':1.2,'assists':1.5,'steals':3,'blocks':3,'turnovers':-1}
THRESHOLDS=(4,6,8,12)
BLENDS=(0,.25,.5,.75,1)

def build_rows(records, cutoff='2026-11-18'):
    groups=defaultdict(list); excluded=Counter()
    for r in records:
        day=str(r.get('game_date',''))[:10]; pid=str(r.get('nba_id','')); team=r.get('team'); game=r.get('game'); source=r.get('source','')
        if len(day)!=10 or day>=cutoff or not pid.isdigit() or not team or not isinstance(game,str) or team not in game.split('@') or not source.startswith('https://www.nba.com/game/'):
            excluded['identity_or_cutoff']+=1;continue
        complete=all(type(r.get(k)) in (int,float) and math.isfinite(r[k]) and 0<=r[k]<=150 for k in WEIGHTS) and type(r.get('minutes')) in (int,float) and 5<=r['minutes']<=60
        groups[pid,team].append((day,r,complete))
    out=[]
    for (pid,team), rows in sorted(groups.items()):
        rows=sorted(rows,key=lambda x:x[0]);counts=Counter(x[0] for x in rows)
        for i in range(6,len(rows)):
            window=rows[i-6:i+1]
            if any(counts[d]!=1 or not c for d,r,c in window):
                excluded['incomplete_or_duplicate_window']+=1;continue
            h=[r for d,r,c in window[:-1]]; day,t,_=window[-1]
            def agg(z):
                m=sum(r['minutes'] for r in z); f=sum(sum(r[k]*v for k,v in WEIGHTS.items()) for r in z)
                return m/len(z),f/m
            m6,r6=agg(h);m4,r4=agg(h[-4:]);m2,r2=agg(h[-2:]);mold,rold=agg(h[:-2]);actual=sum(t[k]*v for k,v in WEIGHTS.items())
            out.append(dict(date=day,game=t['game'],id=pid,team=team,m6=m6,m4=m4,m2=m2,mold=mold,r6=r6,r4=r4,r2=r2,rold=rold,actual_minutes=t['minutes'],actual_rate=actual/t['minutes'],actual_fd=actual,history_dates=[d for d,r,c in window[:-1]]))
    return out,dict(excluded)

def forecast(r,policy,threshold=6,blend=.5):
    # Forecast change only from earlier games; do not read target role/outcomes.
    if policy=='six':return r['m6'],r['r6']
    if policy=='four':return r['m4'],r['r4']
    if policy=='two':return r['m2'],r['r2']
    if policy=='fixed_mix':return (r['m6']+r['m2'])/2,(r['r6']+r['r2'])/2
    if policy not in ('adaptive_minutes','adaptive_rate','adaptive_both'):raise ValueError('Unknown policy')
    shifted=abs(r['m2']-r['mold'])>=threshold
    w=blend if shifted else 0
    return (r['m6']+w*(r['m2']-r['m6']) if policy!='adaptive_rate' else r['m6'],r['r6']+w*(r['r2']-r['r6']) if policy!='adaptive_minutes' else r['r6'])

def score(rows,policy,threshold=6,blend=.5):
    if not rows:return None
    z=[]
    for r in rows:
        m,rate=forecast(r,policy,threshold,blend);z.append((r['date'],abs(m-r['actual_minutes']),abs(rate-r['actual_rate']),abs(m*rate-r['actual_fd']),m*rate-r['actual_fd']))
    dates=sorted(set(v[0] for v in z))
    return dict(n=len(z),dates=len(dates),minutes_mae=mean(v[1] for v in z),rate_mae=mean(v[2] for v in z),fd_mae=mean(v[3] for v in z),fd_bias=mean(v[4] for v in z),equal_date_fd_mae=mean(mean(v[3] for v in z if v[0]==d) for d in dates),per_date={d:mean(v[3] for v in z if v[0]==d) for d in dates})

def evaluate(rows,train_before='2026-11-12'):
    tr=[r for r in rows if r['date']<train_before];te=[r for r in rows if r['date']>=train_before]
    if len(tr)<30 or len(te)<30:raise ValueError('Insufficient chronological support')
    result={p:score(te,p) for p in ('six','four','two','fixed_mix')}
    fits={}
    for p in ('adaptive_minutes','adaptive_rate','adaptive_both'):
        params=[(t,w) for t in THRESHOLDS for w in BLENDS];t,w=min(params,key=lambda v:(score(tr,p,*v)['equal_date_fd_mae'],v[1],v[0]));fits[p]=dict(threshold=t,blend=w,train=score(tr,p,t,w),test=score(te,p,t,w),shifted_test=score([r for r in te if abs(r['m2']-r['mold'])>=t],p,t,w),shifted_six=score([r for r in te if abs(r['m2']-r['mold'])>=t],'six'))
    return dict(train_n=len(tr),test_n=len(te),train_dates=sorted(set(r['date'] for r in tr)),test_dates=sorted(set(r['date'] for r in te)),comparators=result,fits=fits)

def main():
    p=argparse.ArgumentParser();p.add_argument('archive');p.add_argument('--output',required=True);a=p.parse_args()
    with ZipFile(a.archive) as z:
        if z.testzip():raise ValueError('Bad zip')
        raw=z.read('2026-11-18.json')
    rows,excluded=build_rows(json.loads(raw));result=evaluate(rows)
    with open(a.output,'w') as f:json.dump(dict(research_only=True,source_sha256=hashlib.sha256(raw).hexdigest(),excluded=excluded,result=result,rows=rows),f,indent=2,allow_nan=False)
if __name__=='__main__':main()
