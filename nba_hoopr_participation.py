"""Historical NBA participation and unconditional minutes research.

Use a universe identified exclusively from six prior complete team boxes.
Explicit DNP rows are zeros; absent or conflicting target identities are
unresolved. This is not a current injury report or complete contest pool.
"""
from collections import defaultdict,Counter
from statistics import mean
from math import isfinite

GRID=(0.,.25,.5,.75,1.)


def build_participation(dates,teams,verified,season):
    rows=[];excluded=Counter()
    for club,gids in sorted(teams.items()):
        ordered=sorted(gids,key=lambda g:(dates[g]['day'],g))
        for index,g in enumerate(ordered):
            if index<6:
                continue
            prior=ordered[index-6:index]
            days=[dates[k]['day'] for k in prior]
            if (any(k not in verified for k in prior) or len(set(days))!=6
                    or max(days)>=dates[g]['day']):
                excluded['incomplete_prior_team_window']+=1
                continue
            histories=[verified[k][club] for k in prior]
            universe=set.union(*(set(h) for h in histories))
            for pid in sorted(universe):
                if any(pid not in h for h in histories):
                    excluded['prior_identity_absent']+=1
                    continue
                observed=[h[pid] for h in histories]
                played=[p is not None for p in observed]
                minutes=[p['minutes'] if p is not None else 0. for p in observed]
                if not any(played):
                    excluded['no_prior_played_game']+=1
                    continue
                # Freeze inputs before inspecting target participation.
                row=dict(season=season,game=g,team=club,id=pid,
                         day=dates[g]['day'].isoformat(),prior_games=prior,
                         prior_days=[d.isoformat() for d in days],
                         p6=mean(played),p2=mean(played[-2:]),
                         played_minutes6=mean(m for m,p in zip(minutes,played) if p),
                         minutes6=mean(minutes))
                target=verified.get(g,{}).get(club,{})
                if pid not in target:
                    row.update(status='unresolved',actual_played=None,actual_minutes=None)
                else:
                    player=target[pid]
                    row.update(status='played' if player is not None else 'explicit_dnp',
                               actual_played=player is not None,
                               actual_minutes=player['minutes'] if player is not None else 0.)
                active=[p for p in observed if p is not None]
                recent=[p for p in observed[-2:] if p is not None]
                # Complete FD box values are available from the verified loader.
                # Retain minutes-only support if an older fixture has no FD field.
                total_minutes=sum(p['minutes'] for p in active)
                if total_minutes>0 and all(type(p.get('fd')) in (int,float) and isfinite(p['fd']) for p in active):
                    row['rate6']=sum(p['fd'] for p in active)/total_minutes
                    row['recent_played_minutes']=mean(p['minutes'] for p in recent) if recent else None
                    recent_minutes=sum(p['minutes'] for p in recent)
                    row['rate2']=sum(p['fd'] for p in recent)/recent_minutes if recent_minutes>0 else None
                    row['fd6']=sum(p['fd'] for p in active)/6
                    row['actual_fd']=(None if pid not in target else
                        0. if target[pid] is None else target[pid].get('fd'))
                rows.append(row)
    return rows,dict(excluded)


def prediction(row,weight):
    p=(1-weight)*row['p6']+weight*row['p2']
    return p,p*row['played_minutes6']


def score(rows,weight):
    daily=defaultdict(list);unknown=0;dnp=0
    for r in rows:
        if r['status']=='unresolved':
            unknown+=1
            continue
        p,m=prediction(r,weight)
        y=r['actual_played']
        dnp+=not y
        daily[r['day']].append(((p-float(y))**2,abs(m-r['actual_minutes'])))
    count=sum(map(len,daily.values()))
    result=dict(forecasts=len(rows),resolved=count,unresolved=unknown,explicit_dnp=dnp,
                dates=len(daily))
    if count:
        result.update(equal_date_brier=mean(mean(x[0] for x in v) for v in daily.values()),
                      equal_date_minutes_mae=mean(mean(x[1] for x in v) for v in daily.values()),
                      minutes_mae=mean(x[1] for v in daily.values() for x in v))
    return result


def evaluate(train,test):
    if (not train or not test or max(r['day'] for r in train)>=min(r['day'] for r in test)
            or score(train,0)['resolved']<100 or score(test,0)['resolved']<50):
        raise ValueError('Insufficient chronological participation support')
    fits={str(w):score(train,w) for w in GRID}
    w=min(GRID,key=lambda x:(fits[str(x)]['equal_date_brier'],x))
    return dict(weight=w,training=fits,holdout={'baseline':score(test,0),'fitted':score(test,w)},
                recent_dnp_holdout={'baseline':score([r for r in test if r['p6']<1],0),
                                    'fitted':score([r for r in test if r['p6']<1],w)},
                warning='Historical ESPN box roster support, no injury or target lineup information. Unresolved identities excluded from accuracy, not imputed. No live scoring promotion.')


def production_prediction(row, participation_weight, minutes_weight, rate_weight):
    """Three separate prior-only factors, with recent-data fallback."""
    p,_=prediction(row,participation_weight)
    m=row['played_minutes6']
    rate=row['rate6']
    if row.get('recent_played_minutes') is not None:
        m=(1-minutes_weight)*m+minutes_weight*row['recent_played_minutes']
    if row.get('rate2') is not None:
        rate=(1-rate_weight)*rate+rate_weight*row['rate2']
    return p,m,rate,p*m*rate


def production_support(rows):
    out=[]
    for r in rows:
        fields=('p6','p2','played_minutes6','rate6','fd6')
        if not all(type(r.get(k)) in (float,int) and isfinite(r[k]) for k in fields):
            continue
        if r['status']=='unresolved':
            out.append(r)
        elif type(r.get('actual_fd')) in (float,int) and isfinite(r['actual_fd']):
            out.append(r)
    return out


def production_score(rows,pw,mw,rw):
    return _production_score(rows, lambda row: production_prediction(row,pw,mw,rw))


def _production_score(rows, forecast):
    by_day=defaultdict(list); conditional=defaultdict(list)
    missing=0;dnp=0
    for r in rows:
        if r['status']=='unresolved':
            missing+=1
            continue
        p,m,rate,fp=forecast(r)
        actual=r['actual_fd']; minutes=r['actual_minutes']
        dnp+=r['status']=='explicit_dnp'
        by_day[r['day']].append((abs(fp-actual),fp-actual,abs(p*m-minutes),
                                  (p-float(r['actual_played']))**2))
        if r['actual_played'] and minutes>0:
            conditional[r['day']].append((abs(m-minutes),
                abs(rate-actual/minutes),abs(m*rate-actual)))
    result=dict(forecasts=len(rows),resolved=sum(map(len,by_day.values())),
                unresolved=missing,explicit_dnp=dnp,dates=len(by_day),
                played_positive_minutes=sum(map(len,conditional.values())))
    for data,names in ((by_day,('fd_mae','fd_bias','unconditional_minutes_mae','participation_brier')),
                       (conditional,('played_minutes_mae','played_rate_mae','played_fd_mae'))):
        if data:
            result.update({k:mean(mean(x[i] for x in v) for v in data.values())
                           for i,k in enumerate(names)})
    return result


def participation_direction(row):
    if row['p2'] < row['p6']:
        return 'declining'
    if row['p2'] > row['p6']:
        return 'improving'
    return 'unchanged'


def evaluate_directional_participation(earlier, later):
    """Fit separate participation weights in the first half of the older season."""
    earlier, later = production_support(earlier), production_support(later)
    earlier_dates = sorted({r['day'] for r in earlier})
    later_dates = sorted({r['day'] for r in later})
    if len(earlier_dates) < 20 or len(later_dates) < 10 or earlier_dates[-1] >= later_dates[0]:
        return {'status':'insufficient_chronological_support'}
    split = earlier_dates[len(earlier_dates)//2]
    train = [r for r in earlier if r['day'] < split]
    weights = {}
    support = {}
    for direction in ('declining','improving'):
        cohort = [r for r in train if participation_direction(r) == direction]
        reference = score(cohort,.25)
        support[direction] = reference['resolved']
        weights[direction] = .25
        if reference['resolved'] >= 100 and reference['dates'] >= 10:
            weights[direction] = min(GRID,key=lambda w:(
                score(cohort,w)['equal_date_brier'],abs(w-.25),w))
    weights['unchanged'] = .25

    def compare(rows):
        def forecast(row):
            return production_prediction(row,weights[participation_direction(row)],.25,0)
        return {'baseline':production_score(rows,0,0,0),
                'fixed':production_score(rows,.25,.25,0),
                'directional':_production_score(rows,forecast)}

    latest = later_dates[-1]
    middle = later_dates[(len(later_dates)-1)//2]
    windows = {
        'earlier_holdout':[r for r in earlier if r['day'] >= split],
        'later_first':[r for r in later if r['day'] < middle],
        'later_second':[r for r in later if middle <= r['day'] < latest],
        'latest_date':[r for r in later if r['day'] == latest],
    }
    return dict(status='historical_research_only', fit_before=split,
                later_second_start=middle, latest_date=latest,
                weights=weights, fit_resolved=support, train=compare(train),
                holdouts={name:compare(rows) for name,rows in windows.items()},
                later_by_direction={d:compare([r for r in later if participation_direction(r) == d])
                                    for d in weights})


def evaluate_production(train,test):
    train,test=production_support(train),production_support(test)
    if (not train or not test or max(r['day'] for r in train)>=min(r['day'] for r in test)
            or production_score(train,0,0,0)['resolved']<100
            or production_score(test,0,0,0)['resolved']<50):
        raise ValueError('Insufficient chronological production support')
    # Fix participation weight from the prior benchmark. Independently fit
    # played minutes and played rate on earlier-season observations only.
    pw=.25
    mw=min(GRID,key=lambda w:(production_score(train,pw,w,0)['played_minutes_mae'],w))
    rw=min(GRID,key=lambda w:(production_score(train,pw,mw,w)['played_rate_mae'],w))
    policies={'baseline':(0,0,0),'participation_only':(pw,0,0),
              'minutes_only':(0,mw,0),'rate_only':(0,0,rw),
              'combined':(pw,mw,rw)}
    def compare(rows):
        return {k:production_score(rows,*v) for k,v in policies.items()}
    return dict(weights=dict(participation=pw,played_minutes=mw,played_rate=rw),
                train=compare(train),holdout=compare(test),
                prior_dnp_holdout=compare([r for r in test if r['p6']<1]),
                prior_all_played_holdout=compare([r for r in test if r['p6']==1]),
                warning='Same supported historical player-games; participation weight previously evaluated on later season, exploratory. No target role, injuries or live scoring.')
