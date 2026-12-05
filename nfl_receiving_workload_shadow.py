"""Historical NFL receiving subtotal and workload interval research only.

Season aggregate receiving rates are not weekly forecasts. Workload intervals
are conditional on matched archived outcomes. Neither modifies live scoring.
"""
import argparse
import json
from collections import defaultdict
from math import isfinite
from statistics import mean
from nfl_receiving_efficiency_transfer import validate, YEARS, POSITIONS

GRID = (0,10,25,50,100,200)


def _pairs(seasons):
    validate(seasons)
    out=[]
    for year in YEARS[:-1]:
        prior=seasons[str(year)]
        nxt={r["id"]:r for r in seasons[str(year+1)]}
        for p in prior:
            q=nxt.get(p["id"])
            if q is None or p["position"]!=q["position"] or p["t"]<20 or p["r"]<15 or q["t"]<10:
                continue
            peers=[r for r in prior if r["id"]!=p["id"] and r["position"]==p["position"] and r["t"]>0]
            t=sum(r["t"] for r in peers); c=sum(r["r"] for r in peers); y=sum(r["y"] for r in peers)
            if not t or not c:
                continue
            out.append(dict(year=year,id=p["id"],pos=p["position"],t=p["t"],r=p["r"],y=p["y"],
                peer_catch=c/t,peer_ypt=y/t,peer_ypr=y/c,
                actual=(.5*q["r"]+.1*q["y"])/q["t"],next_t=q["t"],
                stable_team=p["team"]==q["team"] and not p["traded"] and not q["traded"]))
    return out


def _shr(num,den,peer,k):
    return (num+k*peer)/(den+k)


def direct(r,k):
    return _shr(.5*r["r"]+.1*r["y"],r["t"],.5*r["peer_catch"]+.1*r["peer_ypt"],k)


def coherent(r,k,h):
    return _shr(r["r"],r["t"],r["peer_catch"],k)*(.5+.1*_shr(r["y"],r["r"],r["peer_ypr"],h))


def _fit(rows,candidates,predict):
    groups=defaultdict(list)
    for r in rows:
        groups[r["year"]].append(r)
    best=None
    for k in candidates:
        loss=mean(mean(abs(predict(r,k)-r["actual"]) for r in g) for g in groups.values())
        if best is None or loss<best["loss"]-1e-12:
            best=dict(k=k,loss=loss)
    return best


def _score(rows,fn):
    if not rows:
        return dict(n=0,mae=None,bias=None,weighted_mae=None)
    errors=[fn(r)-r["actual"] for r in rows]
    return dict(n=len(rows),mae=mean(map(abs,errors)),bias=mean(errors),
        weighted_mae=sum(abs(e)*r["next_t"] for e,r in zip(errors,rows))/sum(r["next_t"] for r in rows))


def receiving_trial(seasons):
    pairs=_pairs(seasons)
    train=[r for r in pairs if r["year"]<2025]
    test=[r for r in pairs if r["year"]==2025]
    if len(train)<20 or len(test)<10 or {r["year"] for r in train}!={2023,2024}:
        raise ValueError("Insufficient chronological season support")
    d=_fit(train,GRID,direct)
    c=_fit(train,[(k,h) for k in GRID for h in GRID],lambda r,k:coherent(r,*k))
    def assess(g):
        return dict(raw=_score(g,lambda r:direct(r,0)),direct=_score(g,lambda r:direct(r,d["k"])),
            coherent=_score(g,lambda r:coherent(r,*c["k"])),
            position=_score(g,lambda r:.5*r["peer_catch"]+.1*r["peer_ypt"]))
    return dict(train_n=len(train),holdout_n=len(test),fit_direct=d,fit_coherent=c,holdout=assess(test),
        by_position={p:assess([r for r in test if r["pos"]==p]) for p in POSITIONS},
        by_team={str(b).lower():assess([r for r in test if r["stable_team"]==b]) for b in (True,False)})


METRICS=("carries","targets","offense_snaps")


def _quant(xs,p):
    z=sorted(xs); v=(len(z)-1)*p; i=int(v)
    return z[i]+(z[min(i+1,len(z)-1)]-z[i])*(v-i)


def _interval(rows):
    e=[r["actual"]-r["four_game"] for r in rows]
    return (_quant(e,.1),_quant(e,.9))


def _band(r):
    return "low" if r["four_game"] < (30 if r["metric"]=="offense_snaps" else 3) else "high"


def _range_score(rows,fn):
    if not rows:
        return dict(n=0,coverage=None,width=None,interval_score=None)
    values=[]
    for r in rows:
        q=fn(r); lo=max(0,r["four_game"]+q[0]); hi=max(lo,r["four_game"]+q[1])
        width=hi-lo
        values.append((lo<=r["actual"]<=hi,width,width+10*max(lo-r["actual"],0)+10*max(r["actual"]-hi,0)))
    return dict(n=len(rows),coverage=mean(v[0] for v in values),width=mean(v[1] for v in values),
                interval_score=mean(v[2] for v in values))


def workload_trial(rows):
    seen=set()
    for r in rows:
        key=(r["season"],r["game"],r["player_id"],r["metric"])
        if (key in seen or r["season"] not in (2025,2026) or r["metric"] not in METRICS
                or not all(isinstance(r[k],str) and r[k] for k in ("game","player_id"))
                or any(type(r[k]) not in (int,float) or not isfinite(r[k]) or r[k]<0 for k in ("actual","four_game"))):
            raise ValueError("Invalid or duplicate workload row")
        seen.add(key)
    output={}
    for m in METRICS:
        tr=[r for r in rows if r["metric"]==m and r["season"]==2025]
        te=[r for r in rows if r["metric"]==m and r["season"]==2026]
        if len(tr)<20 or not te:
            output[m]=dict(status="insufficient",train_n=len(tr),holdout_n=len(te))
            continue
        pool=_interval(tr); bands={}
        for b in ("low","high"):
            g=[r for r in tr if _band(r)==b]; n=len(g)
            q=_interval(g) if n>=20 else pool
            bands[b]=dict(n=n,bounds=tuple(p+(v-p)*n/(n+30) for p,v in zip(pool,q)))
        output[m]=dict(train_n=len(tr),pool=pool,bands=bands,
            pooled=_range_score(te,lambda r:pool),
            conditional=_range_score(te,lambda r:bands[_band(r)]["bounds"]))
    return output


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("receiving_archive")
    p.add_argument("workload_archive")
    p.add_argument("--output",required=True)
    a=p.parse_args()
    with open(a.receiving_archive,encoding="utf-8") as f:
        seasons=json.load(f)["seasons"]
    with open(a.workload_archive,encoding="utf-8") as f:
        rows=json.load(f)["detail"]
    with open(a.output,"w",encoding="utf-8") as f:
        json.dump(dict(research_only=True,receiving=receiving_trial(seasons),workload=workload_trial(rows)),
                  f,indent=2,allow_nan=False)


if __name__=="__main__":
    main()
