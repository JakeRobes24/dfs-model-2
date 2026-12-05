"""Grade exact NFL passing/rushing capture with original input replay."""
import hashlib
import json
from collections import Counter
from statistics import mean
from math import isfinite
from nfl_pass_rush_capture import build_capture,valid_counts,FIELDS,WEIGHTS,DECLARED,VERSION
from nfl_receiving_shadow_capture import _stamp

def grade(receipt_raw,archive,contest_raw,daily_raw,identity_raw,actuals,*,evidence=None):
    r=json.loads(receipt_raw)
    if r.get('schema')!=VERSION:raise ValueError('Wrong capture schema')
    expected=build_capture(archive,contest_raw,daily_raw,identity_raw,contest_id=r['contest_id'],season=r['season'],week=r['week'],captured_at=r['captured_at'],single_game=r['single_game'])
    if r!=expected:raise ValueError('Frozen receipt does not reproduce from original inputs')
    cap=_stamp(r['captured_at']);tips={k:_stamp(v) for k,v in r['scheduled_kickoffs'].items()}
    scope='recovered';digest=hashlib.sha256(receipt_raw).hexdigest()
    if evidence is not None:
        if (evidence.get('receipt_sha256')!=digest or evidence.get('provenance_verified') is not True
            or not str(evidence.get('source') or '').strip() or not str(evidence.get('record_id') or '').strip()
            or not cap<=_stamp(evidence['observed_at'])<min(tips.values())):raise ValueError('Invalid independent timing evidence')
        scope='timed' if cap>=DECLARED else 'predeclaration'
    actual={}
    for a in actuals:
        if a['id'] in actual or a['id'] not in r['player_status']:raise ValueError('Duplicate or unknown outcome ID')
        actual[a['id']]=a
    coverage=Counter();pairs=[]
    for p in r['projections']:
        a=actual.get(p['id']);pos=p['position']
        if a is None:coverage['missing']+=1;continue
        if a.get('identity_verified') is not True or (a.get('gsis_id'),a.get('game'),a.get('team'))!=(p['identity']['gsis_id'],p['game'],p['team']):raise ValueError('Outcome identity mismatch')
        if a.get('final') is not True or not str(a.get('source') or '').strip() or _stamp(a['observed_at'])<=tips[p['game']]:
            coverage['unverified_final']+=1;continue
        if a.get('participation')!='played':coverage['not_verified_played']+=1;continue
        c={k:a.get(k) for k in FIELDS[pos]}
        snaps=a.get('offense_snaps')
        if not valid_counts(c,pos,True) or type(snaps) not in (int,float) or not isfinite(snaps) or snaps<=0 or snaps!=int(snaps) or not 0<=c[FIELDS[pos][0]]<=snaps:
            coverage['incomplete_or_invalid_workload']+=1;continue
        coverage['paired']+=1
        pairs.append(dict(id=p['id'],position=pos,game=p['game'],actual=c,subtotal=sum(c[k]*w for k,w in WEIGHTS[pos].items()),forecasts=p['forecasts']))
    return dict(schema='nfl-pass-rush-grade-v1',scope=scope,certified=False,contest_id=r['contest_id'],season=r['season'],week=r['week'],single_game=r['single_game'],receipt_sha256=digest,coverage=dict(coverage),frozen_supported=len(r['projections']),metrics=metrics(pairs),pairs=pairs)

def metrics(pairs):
    result={}
    for pos in FIELDS:
        rows=[p for p in pairs if p['position']==pos]
        if not rows:continue
        result[pos]={}
        for method in ('daily','personal','pooled'):
            result[pos][method]=dict(n=len(rows),subtotal_mae=mean(abs(p['forecasts'][method]['subtotal']-p['subtotal']) for p in rows),
                **{k+'_mae':mean(abs(p['forecasts'][method]['components'][k]-p['actual'][k]) for p in rows) for k in FIELDS[pos]},
                **{k+'_brier':mean((p['forecasts'][method]['probabilities'][k]-int(p['actual'][k]>0))**2 for p in rows) for k in rows[0]['forecasts'][method]['probabilities']})
    return result

def aggregate(grades):
    streams={};seen=set()
    for g in grades:
        if g.get('schema')!='nfl-pass-rush-grade-v1':raise ValueError('Wrong grade schema')
        k=(g['season'],g['single_game'],g['scope']);w=(*k,g['week'])
        if w in seen:raise ValueError('Use one capture per season/week/format/scope')
        seen.add(w);streams.setdefault(k,[]).append(g)
    out=[]
    for k,gs in streams.items():
        for pos in FIELDS:
            supported=[g for g in gs if pos in g['metrics']]
            pairs=[p for g in supported for p in g['pairs'] if p['position']==pos]
            status='exploratory_only' if k[2]!='timed' else 'insufficient_prospective_evidence'
            if k[2]=='timed' and len(supported)>=4 and len(pairs)>=100:status='needs_independent_validation'
            out.append(dict(season=k[0],single_game=k[1],scope=k[2],position=pos,weeks=len(supported),pairs=len(pairs),metrics=metrics(pairs),equal_week_subtotal_mae={m:mean(g['metrics'][pos][m]['subtotal_mae'] for g in supported) for m in ('daily','personal','pooled')} if supported else {},review_status=status))
    return out
