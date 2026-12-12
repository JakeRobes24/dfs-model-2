"""Historical touchdown conversion with matched field-position buckets."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import expm1
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from nfl_multi_td_replay import multi_td_probability
from nfl_play_opportunity_research import extract
from nfl_public_weekly_research import YEARS, num
from nfl_snap_pressure_research import calendar, records, stat_index

BANDS = ('inside5','red_zone','outside20')
TD_FIELDS = {'carries':'rushing_tds','targets':'receiving_tds'}
POSITIONS = {'carries':{'QB','RB','WR','TE'},'targets':{'RB','WR','TE'}}
GRID = (0,4,10,20,40,80)
LOCATION_MIX = (4,10,20,40)


def join(extracted, stats, touchdowns):
    rows, missing = [], Counter()
    for (game, team, pid), s in stats.items():
        position = s['position']
        for channel, allowed in POSITIONS.items():
            if position not in allowed:
                continue
            n = s[channel]
            t = touchdowns.get((game,team,pid,channel))
            if n is None or t is None or not 0<=t<=n:
                missing['invalid_weekly']+=1
                continue
            rec = extracted.get((game,team,pid),{})
            e = rec.get(channel,0)
            kneels = rec.get('kneels',0) if channel=='carries' else 0
            if e!=n:
                missing['unreconciled_count']+=1
                continue
            volume = [rec.get(f'loc_{channel}_{b}',0) for b in BANDS]
            events = [rec.get(f'td_{channel}_{b}',0) for b in BANDS]
            if sum(volume)!=n-kneels or sum(events)!=t or any(not 0<=v<=a for a,v in zip(volume,events)):
                missing['unreconciled_location_or_touchdowns']+=1
                continue
            if not sum(volume) and not any((s.get(k) or 0)>0 for k in ('targets','carries','attempts','sacks_suffered') if k!=channel):
                missing['no_competitive_action_in_either_channel']+=1
                continue
            rows.append(dict(year=s['year'],week=s['week'],game=game,team=team,id=pid,
                             channel=channel,position=position,volume=volume,events=events))
    return rows,dict(missing)


def make_pairs(rows, teams):
    index = {(r['year'],r['week'],r['team'],r['id'],r['channel']):r for r in rows}
    if len(index)!=len(rows):
        raise ValueError('Duplicate weekly location rows')
    cohort, own, output = defaultdict(Counter), defaultdict(Counter), []
    by_week = defaultdict(list)
    for r in rows:
        by_week[r['year'],r['week']].append(r)
    for (year,week), batch in sorted(by_week.items()):
        for r in batch:
            pid, team, channel = (r[k] for k in ('id','team','channel'))
            past = sorted(w for w in teams[year,team] if w<week)[-4:]
            group = (year,channel,r['position'])
            prior = [index.get((year,w,team,pid,channel)) for w in past]
            peer = cohort[group]-own[group,pid]
            if len(prior)!=4 or any(h is None or h['position']!=r['position'] for h in prior):
                continue
            counts = [sum(h['volume'][i] for h in prior) for i in range(3)]
            if not sum(counts) or min(peer['n',i] for i in range(3))<20:
                continue
            events = [sum(h['events'][i] for h in prior) for i in range(3)]
            peer_n = [peer['n',i] for i in range(3)]
            peer_td = [peer['td',i] for i in range(3)]
            output.append(dict(year=year,week=week,position=r['position'],id=pid,team=team,game=r['game'],
                               channel=channel,actual=sum(r['events']),counts=counts,events=events,
                               peer_n=peer_n,peer_td=peer_td))
        for r in batch:
            group = (year,r['channel'],r['position'])
            facts = {(label,i):qty for label,values in [('n',r['volume']),('td',r['events'])]
                     for i,qty in enumerate(values)}
            cohort[group].update(facts)
            own[group,r['id']].update(facts)
    return output


def forecast(row, weight, *, field_position=False, mix_weight=0):
    c,e,n,t=(row[k] for k in ('counts','events','peer_n','peer_td'))
    if not field_position:
        c,e,n,t=map(lambda v:[sum(v)],(c,e,n,t))
    total, pool = sum(c), sum(n)
    expected_locations = [(a+mix_weight*f/pool)*total/(total+mix_weight)/4 for a,f in zip(c,n)]
    return sum(exposure*(b+weight*d/f)/(a+weight) if a+weight>0 else exposure*d/f
               for exposure,a,b,f,d in zip(expected_locations,c,e,n,t))


def evaluate(rows):
    result={}
    for channel,positions in POSITIONS.items():
        train=[r for r in rows if r['channel']==channel and r['year']==2025]
        test=[r for r in rows if r['channel']==channel and r['year']==2026]
        if min(len(train),len(test))<50:
            result[channel]={'n':len(test),'status':'insufficient_support'}
            continue
        def grade(group,w,location,mix=0,*,tails=False):
            if not group:
                return {'n':0}
            means = [forecast(r,w,field_position=location,mix_weight=mix) for r in group]
            actuals = [r['actual'] for r in group]
            result = dict(n=len(group),events=sum(t>0 for t in actuals),
                          mae=mean(abs(mu-t) for mu,t in zip(means,actuals)),
                          brier=mean((-expm1(-mu)-(t>0))**2 for mu,t in zip(means,actuals)))
            if tails:
                tail_probabilities = multi_td_probability(means)
                result.update(multi_td_events=sum(t>=2 for t in actuals),
                              multi_td_mean_probability=float(mean(tail_probabilities)),
                              multi_td_brier=float(mean((p-(t>=2))**2
                                                        for p,t in zip(tail_probabilities,actuals))))
            return result
        fit={m:min(GRID,key=lambda w:(grade(train,w,m)['brier'],w)) for m in (False,True)}
        weights,mix=min(((w,m) for w in GRID for m in LOCATION_MIX),
                        key=lambda x:(grade(train,x[0],True,x[1])['brier'],x))
        def both(group):
            return dict(overall_rate=grade(group,fit[False],False,tails=True),
                        location_rates=grade(group,fit[True],True,tails=True),
                        pooled_location_mix=grade(group,weights,True,mix,tails=True))
        result[channel]=dict(train=len(train),weights={'overall_rate':fit[False],'location_rates':fit[True],
                             'pooled_location_mix_rate':weights,'pooled_location_mix_share':mix},holdout=both(test),
                by_position={p:both([r for r in test if r['position']==p]) for p in sorted(positions)})
    return result


def run(path):
    with ZipFile(path) as src:
        meta=json.loads(src.read('summary.json'))['provenance']
        def verified(name,member):
            raw=src.read(member)
            if sha256(raw).hexdigest()!=meta[name]['sha256']:
                raise ValueError('Source fingerprint mismatch: '+name)
            return raw
        sched=verified('schedule','schedule.csv')
        games,teams=calendar(sched)
        data=[]; coverage={}
        for year in YEARS:
            weekly=verified('player_'+str(year),f'player_{year}.csv')
            pbp=verified('pbp_'+str(year),f'pbp_{year}.csv.gz')
            stats,_=stat_index(weekly,year,games)
            touchdowns={}
            for r in records(weekly,('game_id','team','player_id',*TD_FIELDS.values())):
                key=r['game_id'],r['team'],r['player_id']
                if key not in stats:
                    continue
                for c,k in TD_FIELDS.items():
                    full=(*key,c)
                    if full in touchdowns:
                        raise ValueError('Duplicate touchdown counting identity')
                    touchdowns[full]=num(r[k],integer=True,nonnegative=True)
            extracted, _=extract(pbp,year,games,{},include_kneels=True,include_td_locations=True)
            rows,missing=join(extracted,stats,touchdowns)
            data.extend(rows);coverage[year]=dict(accepted=len(rows),excluded=missing)
    return dict(research_only=True,archive_sha256=sha256(path.read_bytes()).hexdigest(),
                coverage=coverage,results=evaluate(make_pairs(data,teams)))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('archive',type=Path);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    a.output.write_text(json.dumps(run(a.archive),indent=2,allow_nan=False)+'\n')
