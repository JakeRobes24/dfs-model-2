"""Prior-date source-weight and uncertainty challengers, research only.

Caller must provide exact normalized eligible played outcomes and frozen forecasts.
Run separately by sport, metric, contest type, policy, forecast stage, timing scope
and upstream family. Recovered evidence does not establish pre-lock freshness.
Neither function changes live scoring or measures tournament odds.
"""
from collections import defaultdict
from datetime import date
from math import isfinite
from statistics import mean


def _finite(x):
    if isinstance(x, bool):
        return False
    try:
        return isfinite(float(x))
    except (ValueError, TypeError, OverflowError):
        return False


def _split(rows, target, numeric, *, scope):
    day = date.fromisoformat(target)
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("Explicit evaluation scope required")
    past, current, seen = [], [], set()
    for r in rows:
        d = date.fromisoformat(r["date"])
        pid = r["id"]
        if not isinstance(pid, str) or not pid.strip() or r.get("scope") != scope:
            raise ValueError("Identity or scope mismatch")
        key = (d, pid)
        if key in seen:
            raise ValueError("Duplicate contest-player date")
        seen.add(key)
        if d > day or r.get("outcome_status") != "played":
            continue
        if not all(_finite(r.get(k)) for k in numeric):
            continue
        x = dict(r, **{k:float(r[k]) for k in numeric})
        (past if d < day else current).append(x)
    return past, current


def _date_count(rows):
    return len({r["date"] for r in rows})


def _fit(rows, *, min_dates, min_rows, shrink, cap):
    if len(rows) < min_rows or _date_count(rows) < min_dates:
        return None
    days = defaultdict(list)
    for r in rows:
        days[r["date"]].append(r)
    numerator = mean(mean((r["source"]-r["reviewed"])*(r["actual"]-r["reviewed"])
                          for r in g) for g in days.values())
    denominator = mean(mean((r["source"]-r["reviewed"])**2
                            for r in g) for g in days.values())
    raw = max(0., min(cap, numerator/denominator)) if denominator > 0 else 0.
    return raw * len(rows)/(len(rows)+shrink)


def _salary_band(r):
    return "under5k" if r["salary"] < 5000 else "5to8k" if r["salary"] < 8000 else "8kplus"


def source_weight_trial(rows, *, target, scope, min_dates=2, min_rows=30,
                        shrink=30., cap=.5):
    """Learn a bounded single-family increment versus the reviewed forecast.

    Date-balanced least squares, shrink toward zero, then shrink supported salary
    weights toward the global fit. This estimates incremental fit, not provider
    independence. Use no extra vote when history is insufficient.
    """
    if min_dates < 2 or min_rows < 1 or not _finite(shrink) or shrink < 0 or not 0 <= cap <= 1:
        raise ValueError("Invalid source policy")
    past, current = _split(rows,target,("actual","daily","reviewed","source","salary"),scope=scope)
    past = [r for r in past if r["salary"] > 0]
    current = [r for r in current if r["salary"] > 0]
    def fit(g):
        return _fit(g,min_dates=min_dates,min_rows=min_rows,shrink=shrink,cap=cap)
    weight = fit(past)
    if weight is None:
        return dict(status="insufficient",training_rows=len(past),training_dates=_date_count(past),
                    evaluated_rows=len(current),certified=False)
    bands = {}
    for b in ("under5k","5to8k","8kplus"):
        g = [r for r in past if _salary_band(r)==b]
        w = fit(g)
        bands[b] = dict(n=len(g),local_supported=w is not None,
                        weight=weight if w is None else weight+(w-weight)*len(g)/(len(g)+shrink))
    def mae(f):
        return mean(abs(f(r)-r["actual"]) for r in current) if current else None
    return dict(status="shadow",weight=weight,cohort_weights=bands,training_rows=len(past),
                training_dates=_date_count(past),evaluated_rows=len(current),
                daily_mae=mae(lambda r:r["daily"]),reviewed_mae=mae(lambda r:r["reviewed"]),
                source_mae=mae(lambda r:r["source"]),
                fixed25_mae=mae(lambda r:.75*r["reviewed"]+.25*r["source"]),
                learned_mae=mae(lambda r:r["reviewed"]+weight*(r["source"]-r["reviewed"])),
                cohort_mae=mae(lambda r:r["reviewed"]+bands[_salary_band(r)]["weight"]*(r["source"]-r["reviewed"])),
                certified=False)


def _quantile(xs,p):
    z=sorted(xs)
    i=(len(z)-1)*p
    k=int(i)
    return z[k]+(z[min(k+1,len(z)-1)]-z[k])*(i-k)


def _interval(rows):
    errors=[r["actual"]-r["reviewed"] for r in rows]
    return (_quantile(errors,.1),_quantile(errors,.9))


def _projection_band(r):
    return "under15" if r["reviewed"] < 15 else "15to30" if r["reviewed"] < 30 else "30plus"


def _shrink_interval(local, pool, n, shrink):
    f=n/(n+shrink)
    return tuple(p+(q-p)*f for p,q in zip(pool,local))


def _score(rows, interval):
    if not rows:
        return dict(n=0,coverage=None,width=None,interval_score=None)
    covers,widths,losses=[],[],[]
    for r in rows:
        lo,hi=interval(r)
        lo+=r["reviewed"]; hi+=r["reviewed"]
        width=hi-lo
        covers.append(lo<=r["actual"]<=hi)
        widths.append(width)
        losses.append(width+10*max(lo-r["actual"],0)+10*max(r["actual"]-hi,0))
    return dict(n=len(rows),coverage=mean(covers),width=mean(widths),interval_score=mean(losses))


def uncertainty_trial(rows, *, target, scope, min_dates=2, min_rows=30, shrink=30.,
                      personal_min_dates=5):
    """Compare prior residual P10/P90 intervals, pooled vs pregame-point bands.

    Optional player-specific interval uses an upstream verified stable player key
    within the same forecast band and at least five earlier distinct dates.
    It falls back to the cohort whenever unsupported. No target outcome in fit.
    Conditional on played; not a distribution of availability or roster totals.
    """
    if min_dates < 2 or min_rows < 1 or personal_min_dates < 5 or not _finite(shrink) or shrink < 0:
        raise ValueError("Invalid uncertainty policy")
    past,current=_split(rows,target,("actual","reviewed"),scope=scope)
    if len(past)<min_rows or _date_count(past)<min_dates:
        return dict(status="insufficient",training_rows=len(past),certified=False)
    pool=_interval(past)
    bands={}
    for b in ("under15","15to30","30plus"):
        g=[r for r in past if _projection_band(r)==b]
        q=_interval(g) if len(g)>=min_rows and _date_count(g)>=min_dates else pool
        bands[b]=dict(n=len(g),bounds=_shrink_interval(q,pool,len(g),shrink) if g else pool)
    by_player=defaultdict(list)
    for r in past:
        p=r.get("stable_player_id")
        if isinstance(p,str) and p.strip():
            by_player[p,_projection_band(r)].append(r)
    def cohort(r):
        return bands[_projection_band(r)]["bounds"]
    supported=set()
    def personal(r):
        p=r.get("stable_player_id")
        g=by_player.get((p,_projection_band(r)),[]) if isinstance(p,str) else []
        if _date_count(g)<personal_min_dates:
            return cohort(r)
        supported.add(r["id"])
        return _shrink_interval(_interval(g),cohort(r),len(g),shrink)
    personalized=_score(current,personal)
    return dict(status="shadow",training_rows=len(past),training_dates=_date_count(past),
                pool=pool,bands=bands,pooled=_score(current,lambda r:pool),
                conditional=_score(current,cohort),personalized=personalized,
                personal_supported=len(supported),
                cohorts={b:dict(pooled=_score(g,lambda r:pool),conditional=_score(g,cohort))
                         for b in bands for g in [[r for r in current if _projection_band(r)==b]]},
                certified=False)
