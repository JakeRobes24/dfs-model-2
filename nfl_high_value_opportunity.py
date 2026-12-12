"""Chronological red-zone and inside-five count research, not live scoring.

Use only reconciled positive-opportunity observations. Target inclusion is
conditional on observed opportunities, not a pregame participation forecast.
Four consecutive prior completed team games required; missing rows are not
zeros. No first-read inference or future workload in the predictor.
"""
from collections import defaultdict,Counter
from statistics import mean
import math

GRID=(0,4,10,20,40)
METRICS=('red_zone','inside5')
POSITIONS={'carries':('QB','RB','WR','TE'),'targets':('RB','WR','TE')}


def pairs(rows,calendar,*,include_explicit_zero=False):
    by_key={}
    for r in rows:
        k=(r['year'],r['week'],r['team'],r['id'],r['channel'])
        if k in by_key:
            raise ValueError('Duplicate player-week opportunity row')
        n,z,f=(r[x] for x in ('opportunities','red_zone','inside5'))
        if any(type(x) is not int for x in (n,z,f)) or not 0<=f<=z<=n or (n==0 and (not include_explicit_zero or r.get('explicit_zero_with_other_opportunity') is not True)):
            raise ValueError('Invalid reconciled opportunity counts')
        if calendar.get((r['year'],r['team']),{}).get(r['week'],(None,))[0]!=r['game']:
            raise ValueError('Opportunity row outside completed team schedule')
        by_key[k]=r
    rows=sorted(rows,key=lambda r:(r['year'],r['week'],r['team'],r['id'],r['channel']))
    # Position prior excludes the focal player, including any earlier team.
    totals=defaultdict(Counter); own=defaultdict(Counter)
    output=[]; excluded=Counter(); coverage=Counter()
    weeks=defaultdict(list)
    for r in rows:
        weeks[r['year'],r['week']].append(r)
    for (year,week),group in sorted(weeks.items()):
        for r in group:
            ch,pos=r['channel'],r['position']
            if pos not in POSITIONS.get(ch,()):
                continue
            label=(year,ch,pos)
            coverage[label]+=1
            earlier=sorted(w for w in calendar[year,r['team']] if w<week)[-4:]
            h=[by_key.get((year,w,r['team'],r['id'],ch)) for w in earlier]
            if len(h)!=4 or any(x is None or x['position']!=pos for x in h):
                excluded['missing_consecutive_history' if include_explicit_zero else 'missing_consecutive_positive_history']+=1
                continue
            prior=sum(x['opportunities'] for x in h)
            if prior<1:
                excluded['no_prior_channel_opportunities']+=1
                continue
            ref=totals[label]-own[label,r['id']]
            if ref['opportunities']<100:
                excluded['insufficient_earlier_position_support']+=1
                continue
            for metric in METRICS:
                output.append(dict(year=year,week=week,game=r['game'],team=r['team'],id=r['id'],
                    position=pos,channel=ch,metric=metric,history_weeks=earlier,
                    prior_n=prior,prior_count=sum(x[metric] for x in h),
                    forecast_volume=prior/4,actual_volume=r['opportunities'],actual=r[metric],
                    position_rate=ref[metric]/ref['opportunities']))
        # Update prior only AFTER every forecast for the current week.
        for r in group:
            label=(year,r['channel'],r['position'])
            counts={k:r[k] for k in ('opportunities',*METRICS)}
            totals[label].update(counts);own[label,r['id']].update(counts)
    return output,dict(excluded),[dict(year=y,channel=c,position=p,**{('supported_rows' if include_explicit_zero else 'positive_rows'):n},
        evaluated_rows=sum(r['year']==y and r['channel']==c and r['position']==p and r['metric']=='red_zone' for r in output))
        for (y,c,p),n in sorted(coverage.items())]


def forecast(r,weight):
    return r['forecast_volume']*(r['prior_count']+weight*r['position_rate'])/(r['prior_n']+weight)


def metrics(rows,weight):
    if not rows:
        return {'n':0}
    errors=[];weeks=defaultdict(list);conditional=[]
    for r in rows:
        pred=forecast(r,weight);err=pred-r['actual']
        errors.append(err);weeks[r['week']].append(err**2)
        # Diagnostic only: actual-volume error never enters prediction or fit.
        conditional.append(abs(pred*r['actual_volume']/r['forecast_volume']-r['actual']))
    return dict(n=len(rows),weeks=len(weeks),players=len({r['id'] for r in rows}),
        mae=mean(abs(e) for e in errors),bias=mean(errors),
        equal_week_mse=mean(mean(v) for v in weeks.values()),
        conditional_actual_volume_mae=mean(conditional))


def evaluate(rows):
    result={}
    for ch in POSITIONS:
        for metric in METRICS:
            sample=[r for r in rows if r['channel']==ch and r['metric']==metric]
            train=[r for r in sample if r['year']==2025]
            test=[r for r in sample if r['year']==2026]
            label=f'{ch}_{metric}'
            if len(train)<100 or len(test)<50:
                result[label]=dict(status='insufficient_support',train_n=len(train),test_n=len(test))
                continue
            fits={str(w):metrics(train,w) for w in GRID}
            w=min(GRID,key=lambda v:(fits[str(v)]['equal_week_mse'],v))
            result[label]=dict(status='historical_comparison',weight=w,train=fits,
                holdout={'baseline':metrics(test,0),'candidate':metrics(test,w)},
                by_position={pos:{'baseline':metrics([r for r in test if r['position']==pos],0),
                                  'candidate':metrics([r for r in test if r['position']==pos],w)}
                             for pos in POSITIONS[ch]},
                by_week={str(week):{'baseline':metrics([r for r in test if r['week']==week],0),
                                   'candidate':metrics([r for r in test if r['week']==week],w)}
                         for week in sorted({r['week'] for r in test})})
    return result


def zero_channel_rows(extracted, stats):
    """Only explicit counting-stat zeros with another positive offensive opportunity.

    Do not infer participation from roster membership, missing stats, or missing
    PBP. A conflicting attributed PBP count invalidates the explicit zero.
    """
    rows=[]
    for (g,t,p),s in stats.items():
        for channel,positions in POSITIONS.items():
            if s['position'] not in positions or s.get(channel) != 0:
                continue
            others=[s.get(k) for k in ('carries','targets','attempts','sacks_suffered') if k!=channel]
            if not any(type(v) is int and v>0 for v in others):
                continue
            if extracted.get((g,t,p),{}).get(channel,0)!=0:
                continue
            rows.append(dict(year=s['year'],week=s['week'],game=g,team=t,opponent=s['opp'],
                id=p,position=s['position'],channel=channel,opportunities=0,red_zone=0,inside5=0,
                explicit_zero_with_other_opportunity=True))
    return rows


def counting_coverage(stats, reconciled, zeros):
    """Full weekly counting-stat denominator, separate from benchmark inclusion."""
    counts=defaultdict(Counter)
    for s in stats.values():
        for ch,positions in POSITIONS.items():
            if s['position'] not in positions:
                continue
            k=(s['year'],ch,s['position'])
            n=s.get(ch)
            counts[k]['weekly_rows']+=1
            if n is None:
                counts[k]['unknown_count']+=1
            elif n>0:
                counts[k]['positive_count']+=1
            else:
                counts[k]['explicit_zero_count']+=1
    for r in reconciled:
        if r['position'] not in POSITIONS.get(r['channel'],()):
            continue
        counts[r['year'],r['channel'],r['position']]['reconciled_positive']+=1
    for r in zeros:
        if r['position'] not in POSITIONS.get(r['channel'],()):
            continue
        counts[r['year'],r['channel'],r['position']]['supported_zero']+=1
    if any(c['reconciled_positive']>c['positive_count'] or c['supported_zero']>c['explicit_zero_count']
           for c in counts.values()):
        raise ValueError('Coverage exceeds matching weekly denominator')
    return [dict(year=y,channel=ch,position=p,weekly_rows=c['weekly_rows'],
        unknown_count=c['unknown_count'],positive_count=c['positive_count'],
        explicit_zero_count=c['explicit_zero_count'],reconciled_positive=c['reconciled_positive'],
        unmatched_positive=c['positive_count']-c['reconciled_positive'],
        supported_zero=c['supported_zero'])
        for (y,ch,p),c in sorted(counts.items())]


def qb_competitive_rows(extracted,stats):
    """Reconcile all official carries, then separate noncompetitive kneels."""
    official=[];competitive=[];excluded=Counter()
    for (g,t,p),s in stats.items():
        if s['position']!='QB':
            continue
        n=s.get('carries')
        if type(n) is not int or n<0:
            excluded['missing_weekly_count']+=1
            continue
        e=extracted.get((g,t,p),{})
        k,z,f=(e.get(x,0) for x in ('kneels','rz_carries','inside5_carries'))
        if e.get('carries',0)!=n or e.get('carries_yardline_known',0)!=n:
            excluded['unreconciled_carries_or_yardline']+=1
            continue
        if any(type(x) is not int for x in (k,z,f)) or not 0<=f<=z<=n-k<=n:
            raise ValueError('Incoherent competitive carry counts')
        other=any(type(s.get(x)) is int and s[x]>0 for x in ('attempts','sacks_suffered','targets'))
        # A kneel alone is evidence of participation, but no other offensive
        # opportunity is guaranteed. Exclude that case from the zero cohort.
        if n-k==0 and not other:
            excluded['zero_competitive_without_other_opportunity']+=1
            continue
        row=dict(year=s['year'],week=s['week'],game=g,team=t,opponent=s['opp'],id=p,
                 position='QB',channel='carries',red_zone=z,inside5=f,kneels=k,
                 official_carries=n)
        official.append(dict(row,opportunities=n,explicit_zero_with_other_opportunity=n==0))
        competitive.append(dict(row,opportunities=n-k,explicit_zero_with_other_opportunity=n==k))
    return official,competitive,dict(excluded)


def qb_competitive_comparison(official,competitive,calendar):
    """Same supported QB player-games; fixed earlier-study weight, no refit.

    Both methods predict competitive red-zone and inside-five counts. The
    official-volume method retains kneels in the rate denominator; the
    competitive-volume method removes them from both denominator and workload.
    """
    all_rows,_,_=pairs(official,calendar,include_explicit_zero=True)
    live_rows,_,_=pairs(competitive,calendar,include_explicit_zero=True)
    def key(r):
        return (r['year'],r['week'],r['game'],r['team'],r['id'],r['metric'])
    a={key(r):r for r in all_rows};b={key(r):r for r in live_rows}
    matched=[]
    for token in sorted(a.keys()&b.keys()):
        old,new=a[token],b[token]
        if old['actual']!=new['actual'] or old['history_weeks']!=new['history_weeks']:
            raise ValueError('Competitive cohort target or history differs')
        matched.append(dict(year=new['year'],week=new['week'],game=new['game'],team=new['team'],
            id=new['id'],metric=new['metric'],actual=new['actual'],actual_competitive_volume=new['actual_volume'],
            official_forecast=forecast(old,40),competitive_forecast=forecast(new,40),
            official_volume_forecast=old['forecast_volume'],competitive_volume_forecast=new['forecast_volume']))
    def summarize(rows):
        if not rows:return {'n':0}
        return dict(n=len(rows),weeks=len({r['week'] for r in rows}),
                    players=len({r['id'] for r in rows}),**{
            name+'_mae':mean(abs(r[name+'_forecast']-r['actual']) for r in rows)
            for name in ('official','competitive')},
            official_volume_mae=mean(abs(r['official_volume_forecast']-r['actual_competitive_volume']) for r in rows),
            competitive_volume_mae=mean(abs(r['competitive_volume_forecast']-r['actual_competitive_volume']) for r in rows))
    summary={str(y):{m:summarize([r for r in matched if r['year']==y and r['metric']==m])
                         for m in METRICS} for y in (2025,2026)}
    return dict(summary=summary,official_only=len(a.keys()-b.keys()),competitive_only=len(b.keys()-a.keys()),
                fixed_prior_weight=40,warning='Exploratory matched QB cohort; no claim of prospective accuracy or TD scoring.'),matched
