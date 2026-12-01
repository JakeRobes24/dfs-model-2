"""Historical NBA participation and unconditional minutes research.

Use a universe identified exclusively from six prior complete team boxes.
Explicit DNP rows are zeros; absent or conflicting target identities are
unresolved. This is not a current injury report or complete contest pool.
"""
from collections import defaultdict,Counter
from statistics import mean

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
