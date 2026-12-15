"""Cross-season role-conditioned minutes research on verified ESPN replay rows."""
from collections import defaultdict
from statistics import mean
from math import isfinite
import csv, io, json, hashlib, argparse
from zipfile import ZipFile
from pathlib import Path

GRID=(0,.25,.5,.75,1)

def attach_roles(pairs, raw):
    lookup=defaultdict(list)
    for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        if r['season_type']=='2':
            lookup[r['game_id'],r['team_id'],r['athlete_id']].append(r)
    output=[]
    for p in pairs:
        records=[]
        for g,d in zip([*p['prior_games'],p['game']],[*p['prior_days'],p['day']]):
            found=lookup[g,p['team'],p['id']]
            if len(found)!=1:raise ValueError('Missing or duplicate verified box row')
            r=found[0]
            if r['game_date']!=d or int(r['season'])!=p['season'] or r['did_not_play'].lower()!='false' or r['starter'].lower() not in ('true','false'):
                raise ValueError('Invalid identity or role')
            m=float(r['minutes'])
            if not isfinite(m) or not 5<=m<=98:raise ValueError('Invalid minutes')
            records.append((m,r['starter'].lower()=='true'))
        prior,target=records[:-1],records[-1]
        if len(prior)!=6 or abs(mean(m for m,_ in prior)-p['m6'])>1e-8 or target[0]!=p['actual_minutes'] or max(p['prior_days'])>=p['day']:
            raise ValueError('Verified replay mismatch')
        start=[m for m,s in prior if s]; bench=[m for m,s in prior if not s]
        if min(len(start),len(bench))<2:continue
        output.append(dict(p,last_role=prior[-1][1],target_role=target[1],start_mean=mean(start),bench_mean=mean(bench),start_n=len(start),bench_n=len(bench)))
    return output

def predict(row, weight, oracle=False):
    base=.75*row['m6']+.25*row['m2']
    role=row['target_role'] if oracle else row['last_role']
    m=row['start_mean'] if role else row['bench_mean']
    return (1-weight)*base+weight*m

def score(rows, weight, oracle=False):
    if not rows:return {'n':0}
    daily=defaultdict(list)
    for r in rows:
        m=predict(r,weight,oracle)
        daily[r['day']].append((abs(m-r['actual_minutes']),abs(m*r['rate6']-r['actual_fd'])))
    flat=[x for g in daily.values() for x in g]
    return dict(n=len(rows),dates=len(daily),games=len({r['game'] for r in rows}),minutes_mae=mean(x[0] for x in flat),fd_mae=mean(x[1] for x in flat),equal_date_minutes_mae=mean(mean(x[0] for x in g) for g in daily.values()),equal_date_fd_mae=mean(mean(x[1] for x in g) for g in daily.values()))

def evaluate(train,test):
    if len(train)<100 or len(test)<50 or max(r['day'] for r in train)>=min(r['day'] for r in test):raise ValueError('Insufficient chronological support')
    fit=lambda oracle:min(GRID,key=lambda w:(score(train,w,oracle)['equal_date_minutes_mae'],w))
    w,o=fit(False),fit(True)
    def group(g):return dict(baseline=score(g,0),persistence=score(g,w),perfect_role_diagnostic=score(g,o,True))
    return dict(train=group(train),weights=dict(persistence=w,perfect_role=o),test=group(test),test_switch=group([r for r in test if r['last_role']!=r['target_role']]),test_same=group([r for r in test if r['last_role']==r['target_role']]),train_role_persistence=mean(r['last_role']==r['target_role'] for r in train),test_role_persistence=mean(r['last_role']==r['target_role'] for r in test))

def main():
    p=argparse.ArgumentParser();p.add_argument('archive',type=Path);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    with ZipFile(a.archive) as z:
        if z.testzip():raise ValueError('Invalid ZIP')
        summary=json.loads(z.read('summary.json')); pairs=json.loads(z.read('matched-replay.json'))
        for name,meta in summary['provenance'].items():
            if hashlib.sha256(z.read(name)).hexdigest()!=meta['sha256']:raise ValueError('Source digest mismatch')
        rows={y:attach_roles(pairs[y],z.read('player_box_'+y+'.csv')) for y in ('2026','2027')}
    result=dict(research_only=True,source_zip_sha256=hashlib.sha256(a.archive.read_bytes()).hexdigest(),coverage={y:len(g) for y,g in rows.items()},result=evaluate(rows['2026'],rows['2027']))
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n');print(json.dumps(result,indent=2))
    a.output.with_name('role_matched_rows.json').write_text(json.dumps(rows,allow_nan=False))
if __name__=='__main__':main()
