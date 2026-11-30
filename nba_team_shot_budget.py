"""Historical team shot-volume adjustment; not a live or injury-aware forecast."""
import argparse, json, hashlib, math
from collections import defaultdict, Counter
from statistics import mean
from zipfile import ZipFile

GRID=(0,.25,.5,.75,1)
FIELDS=('fieldGoalsAttempted','freeThrowsAttempted')

def build(records, cutoff='2026-11-18'):
    raw=defaultdict(list)
    for r in records:
        day=str(r.get('game_date',''))[:10]; game=r.get('game',''); team=r.get('team','')
        if len(day)==10 and day<cutoff and len(game.split('@'))==2 and team in game.split('@'):
            raw[day,game,team].append(r)
    good={}; rejected=Counter()
    for key,rows in raw.items():
        ids=[str(r.get('nba_id','')) for r in rows]
        if (len(ids)!=len(set(ids)) or not all(i.isdigit() for i in ids) or not all(
          str(r.get('source','')).startswith('https://www.nba.com/game/') and
          all(type(r.get(k)) in (int,float) and math.isfinite(r[k]) and 0<=r[k]<=150 for k in ('minutes',*FIELDS))
          for r in rows) or abs(sum(r['minutes'] for r in rows)-240)>.05):
            rejected['invalid_or_nonregulation_team_box']+=1;continue
        by={str(r['nba_id']):r['fieldGoalsAttempted']+.44*r['freeThrowsAttempted'] for r in rows if r['minutes']>0}
        good[key]=dict(total=sum(by.values()),players=by)
    teams=defaultdict(list)
    for (day,game,team),r in sorted(good.items()):
        opponent=next(t for t in game.split('@') if t!=team)
        other=good.get((day,game,opponent))
        if other is None or r['total']<=0 or other['total']<=0:
            rejected['missing_other_team_box']+=1;continue
        teams[team].append(dict(day=day,game=game,opponent=opponent,**r,allowed=other['total']))
    result=[]
    for team,games in teams.items():
        for i,t in enumerate(games):
            prior=games[max(0,i-4):i]; opp=[g for g in teams[t['opponent']] if g['day']<t['day']][-4:]
            if len(prior)<4 or len(opp)<4:
                rejected['insufficient_paired_team_history']+=1;continue
            if len({g['day'] for g in prior})!=4 or len({g['day'] for g in opp})!=4 or not all(g['day']<t['day'] for g in prior+opp):
                rejected['ambiguous_team_history']+=1;continue
            own=mean(g['total'] for g in prior); allowed=mean(g['allowed'] for g in opp)
            players=[]
            for pid,actual in t['players'].items():
                if not all(pid in g['players'] for g in prior):continue
                volume=mean(g['players'][pid] for g in prior)
                players.append(dict(id=pid,actual=actual,baseline=volume,share=volume/own))
            result.append(dict(date=t['day'],game=t['game'],team=team,actual=t['total'],own=own,allowed=allowed,
              own_dates=[g['day'] for g in prior],opp_dates=[g['day'] for g in opp],players=players))
    return result,dict(rejected)

def score(rows,w):
    team=[]; player=[]
    for r in rows:
        p=r['own']+w*(r['allowed']-r['own'])
        team.append((r['date'],abs(p-r['actual'])))
        player.extend((r['date'],abs(x['share']*p-x['actual'])) for x in r['players'])
    def metrics(xs):
        if not xs:return None
        days=sorted({d for d,_ in xs}); per={d:mean(e for date,e in xs if date==d) for d in days}
        return dict(n=len(xs),dates=len(days),mae=mean(e for _,e in xs),equal_date_mae=mean(per.values()),per_date=per)
    return dict(team=metrics(team),player=metrics(player))

def evaluate(rows,split='2026-11-11'):
    tr=[r for r in rows if r['date']<split];te=[r for r in rows if r['date']>=split]
    if min(len(tr),len(te))<10 or min(len({r['date'] for r in tr}),len({r['date'] for r in te}))<3:raise ValueError('Insufficient chronological support')
    train=[dict(weight=w,**score(tr,w)) for w in GRID]
    w=min(train,key=lambda r:(r['team']['equal_date_mae'],r['weight']))['weight']
    return dict(train=train,selected_weight=w,test_baseline=score(te,0),test_selected=score(te,w),test_sensitivity=[dict(weight=v,**score(te,v)) for v in GRID],train_games=len({(r['date'],r['game']) for r in tr}),test_games=len({(r['date'],r['game']) for r in te}))

def main():
    p=argparse.ArgumentParser();p.add_argument('archive');p.add_argument('--output',required=True);a=p.parse_args()
    with ZipFile(a.archive) as z:
        if z.testzip():raise ValueError('Bad ZIP')
        b=z.read('2026-11-18.json')
    rows,excluded=build(json.loads(b)); result=evaluate(rows)
    with open(a.output,'w') as f:json.dump(dict(research_only=True,source_sha256=hashlib.sha256(b).hexdigest(),excluded=excluded,result=result,rows=rows),f,indent=2,allow_nan=False)
if __name__=='__main__':main()
