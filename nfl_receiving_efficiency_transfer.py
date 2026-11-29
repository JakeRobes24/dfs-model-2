"""Season-to-season receiving rate shrinkage; not a weekly or live model."""
import argparse
import hashlib
import json
import math
import re
from pathlib import Path
from statistics import mean

YEARS = (2023, 2024, 2025, 2026)
POSITIONS = ('RB', 'WR', 'TE')
GRID = (0, 10, 25, 50, 100, 200, None)
SPECS = {'yards_per_target': ('y','t',20,10),
         'catch_rate': ('r','t',20,10),
         'air_yards_per_target': ('a','t',20,10),
         'yards_per_reception': ('y','r',15,8)}


def validate(seasons):
    if set(seasons) != {str(y) for y in YEARS}:
        raise ValueError('Exactly four chronological seasons required')
    for year, rows in seasons.items():
        seen = set()
        if not isinstance(rows, list) or not rows:
            raise ValueError('Missing season rows')
        for r in rows:
            identity = r.get('id')
            if (not isinstance(identity,str) or not re.fullmatch(r'00-\d+',identity)
                    or identity in seen or r.get('position') not in POSITIONS
                    or not isinstance(r.get('team'),str) or not r['team']
                    or type(r.get('traded')) is not bool
                    or any(type(r.get(k)) is not int for k in ('t','r','y','a','w'))
                    or not 0 <= r['r'] <= r['t'] or not 1 <= r['w'] <= 18
                    or (r['t']==0 and any(r[k]!=0 for k in ('r','y','a')))
                    or (r['r']==0 and r['y']!=0)):
                raise ValueError('Invalid or duplicate season player record')
            seen.add(identity)


def forecast(row, strength):
    if strength is None:
        return row['pos_mean']
    n = row['prior_n']
    return (row['prior']*n + strength*row['pos_mean'])/(n+strength)


def score(rows, strength):
    if not rows:
        return None
    errors = [forecast(r,strength)-r['actual'] for r in rows]
    return dict(n=len(rows),mae=mean(map(abs,errors)),bias=mean(errors),
                weighted_mae=sum(abs(e)*r['next_n'] for r,e in zip(rows,errors))/
                             sum(r['next_n'] for r in rows))


def paired_rows(seasons, metric):
    num,den,minp,mine=SPECS[metric]
    pairs=[]
    for year in YEARS[:-1]:
        prior=seasons[str(year)]
        following={r['id']:r for r in seasons[str(year+1)]}
        pooled={}
        for p in POSITIONS:
            g=[r for r in prior if r['position']==p and r[den]>0]
            if not g:
                raise ValueError('Missing position denominator')
            pooled[p]=sum(r[num] for r in g)/sum(r[den] for r in g)
        for a in prior:
            b=following.get(a['id'])
            if (b is None or a['position']!=b['position']
                    or a[den]<minp or b[den]<mine):
                continue
            pairs.append(dict(year=year,id=a['id'],position=a['position'],
                stable_team=a['team']==b['team'] and not a['traded'] and not b['traded'],
                prior_n=a[den],next_n=b[den],prior=a[num]/a[den],
                actual=b[num]/b[den],pos_mean=pooled[a['position']]))
    return pairs


def evaluate(seasons):
    validate(seasons)
    result={}
    for metric,(_,_,minp,mine) in SPECS.items():
        rows=paired_rows(seasons,metric)
        train=[r for r in rows if r['year']<2025]
        test=[r for r in rows if r['year']==2025]
        if len(train)<20 or len(test)<10:
            raise ValueError('Insufficient matched player-seasons')
        losses=[score(train,k)['mae'] for k in GRID]
        fit=next(k for k,loss in zip(GRID,losses) if loss<=min(losses)+1e-12)
        def split(group):
            return dict(raw=score(group,0),frozen=score(group,fit))
        result[metric]=dict(min_prior=minp,min_eval=mine,train_n=len(train),
            train_unique=len({r['id'] for r in train}),fit=fit,train_mae=losses,
            test=dict(**split(test),position=score(test,None)),
            position={p:split([r for r in test if r['position']==p]) for p in POSITIONS},
            team={str(b).lower():split([r for r in test if r['stable_team']==b])
                  for b in (True,False)})
    return dict(research_only=True,result=result,warning='Season aggregate conditional '
        'receiving rates only; no weekly forecast, volume, injury or live score promotion.')


def assert_match(actual, expected, path='result'):
    if isinstance(expected,dict):
        if not isinstance(actual,dict) or set(actual)!=set(expected):
            raise ValueError('Archive mismatch at '+path)
        for k in expected:
            assert_match(actual[k],expected[k],path+'.'+k)
    elif isinstance(expected,list):
        if not isinstance(actual,list) or len(actual)!=len(expected):
            raise ValueError('Archive mismatch at '+path)
        for i,(a,b) in enumerate(zip(actual,expected)):
            assert_match(a,b,path+'.'+str(i))
    elif type(expected) in (int,float):
        if type(actual) not in (int,float) or not math.isclose(actual,expected,rel_tol=1e-10,abs_tol=1e-10):
            raise ValueError('Archive mismatch at '+path)
    elif actual!=expected:
        raise ValueError('Archive mismatch at '+path)


def replay(path):
    raw=path.read_bytes()
    if len(raw)>2_000_000:
        raise ValueError('Oversized archive')
    packet=json.loads(raw)
    result=evaluate(packet['seasons'])
    assert_match(result['result'],packet['result'])
    return dict(result,archive_sha256=hashlib.sha256(raw).hexdigest(),
                archived_results_matched=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    print(json.dumps(replay(parser.parse_args().archive),indent=2,allow_nan=False))
