"""Grade exact frozen NFL receiving receipts on identical verified outcomes.

A matching hash establishes byte identity, not independent timestamp authenticity.
An optional full-score sensitivity holds all nonreceiving terms and bonuses fixed.
"""
import argparse
from collections import Counter
import hashlib
import json
from math import expm1, isfinite, isclose
from pathlib import Path
import re
from statistics import mean

from game_cluster_validation import review_game_clusters
from nfl_boxscore_reconciliation import compare_outcome
from nfl_daily_audit import audit_nfl_daily, game, team, raw_bytes
from nfl_receiving_shadow_capture import _stamp, METHOD_PREFIXES

METHODS = ('daily', *METHOD_PREFIXES)
FIELDS = ('receptions','receiving_yards','receiving_tds')
WEIGHTS = {'receptions':.5,'receiving_yards':.1,'receiving_tds':6.}
DECLARED = _stamp('2026-12-01T00:00:00-05:00')


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _sha(v):
    return isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) is not None


def _num(x):
    return type(x) in (int,float) and isfinite(x)


def _required_text(x):
    return isinstance(x,str) and bool(x.strip())


def _counts(row, targets, *, actual=False):
    if not _num(targets) or targets<0:
        raise ValueError('Invalid targets')
    if not all(_num(row.get(k)) for k in FIELDS):
        raise ValueError('Missing receiving component')
    c,y,t=(row[k] for k in FIELDS)
    if c<0 or t<0 or (actual and not 0<=t<=c<=targets):
        raise ValueError('Invalid receiving counts')
    if actual and (any(int(v)!=v for v in (targets,c,y,t)) or (c==0 and y!=0)):
        raise ValueError('Invalid actual counts')
    return {k:float(row[k]) for k in FIELDS}


def _fd(c):
    return sum(c[k]*w for k,w in WEIGHTS.items())


def _prob(c):
    return -expm1(-c['receiving_tds'])


def _close(x,y):
    return _num(x) and _num(y) and isclose(x,y,rel_tol=1e-9,abs_tol=1e-8)


def _full_outcome(actual, receiving):
    evidence = actual.get('full_scoring')
    if evidence is None:
        return None, 'missing'
    if not isinstance(evidence, dict):
        return None, 'invalid'
    box = evidence.get('box_stats')
    operator = evidence.get('operator_points')
    if (not _num(operator) or not _required_text(evidence.get('operator_source'))
            or evidence.get('operator_verified') is not True):
        operator = None
    if box is None:
        return (operator, 'operator_observed') if operator is not None else (None, 'unverified')
    if not isinstance(box, dict) or not _required_text(evidence.get('box_source')):
        return None, 'invalid'
    keys = ('receptions', 'rec_yards', 'rec_td')
    if any(box.get(k) != receiving[r] for k,r in zip(keys,FIELDS)):
        return None, 'conflict'
    try:
        result = compare_outcome(stats=box, screenshot_fd=operator)
    except ValueError:
        return None, 'invalid'
    if result['conflict']:
        return None, 'conflict'
    return float(result['review_fd']), result['provenance']


def _full_sensitivity(pairs):
    """Compare the same players by replacing just DAILY's receiving subtotal."""
    counts = Counter(p['actual']['full_fd_provenance'] for p in pairs)
    matched = [p for p in pairs if p['actual']['full_fd'] is not None]
    def metrics(sample):
        return {method: review_game_clusters([
            dict(id=p['id'], game=p['game'], actual=p['actual']['full_fd'], baseline=p['daily_fd'],
                 adjusted=p['daily_fd'] + p['forecasts'][method]['receiving_fd']
                 - p['forecasts']['daily']['receiving_fd'])
            for p in sample]) for method in METHOD_PREFIXES}

    return dict(
        scoring_scope='Only the nonbonus receiving subtotal is replaced. Original DAILY bonuses and other scoring terms remain fixed.',
        outcome_coverage=dict(counts),
        metrics=metrics(matched),
        positive_daily_metrics=metrics([p for p in matched if p['daily_fd'] > 0]),
    )


def grade_receiving(receipt_raw, contest_raw, daily_raw, actuals, *, evidence=None):
    """Require original exports, exact receipt IDs, final sourced outcomes.

    Optional independent receipt evidence is a dict with receipt_sha256,
    observed_at, source, record_id and provenance_verified=True. The caller
    must actually verify it. Missing evidence remains recovered/exploratory.
    Actual rows may also include full_scoring with independently verified
    operator points and/or a source-labeled complete integer scoring box.
    """
    raw=raw_bytes(receipt_raw)
    receipt=json.loads(raw)
    if receipt.get('schema')!='nfl-receiving-shadow-v1' or receipt.get('status')!='shadow':
        raise ValueError('Wrong receipt schema')
    cid=receipt['contest_id']; capture=_stamp(receipt['captured_at'])
    if not isinstance(cid,str) or not cid.isdigit() or type(receipt['single_game']) is not bool:
        raise ValueError('Invalid contest scope')
    season,week=receipt['season'],receipt['week']
    if type(season) is not int or type(week) is not int or not 5<=week<=18 or receipt['historical_cutoff_week']!=week-1:
        raise ValueError('Invalid history cutoff')
    audit=audit_nfl_daily(contest_raw,daily_raw,contest_id=cid,single_game=receipt['single_game'])
    hashes=receipt['hashes']
    if any(hashes.get(k)!=audit[k+'_sha256'] for k in ('contest','daily')):
        raise ValueError('Original input hash mismatch')
    if not all(_sha(hashes.get(k)) for k in ('policy','identities')) or not hashes.get('history') or not all(_sha(v) for v in hashes['history'].values()):
        raise ValueError('Invalid receipt fingerprints')
    pool={p['player_id']:p for p in audit['players']}
    status=receipt['player_status']
    if set(status)!=set(pool) or not all(_required_text(v) for v in status.values()):
        raise ValueError('Receipt must account for entire exact pool')
    tips={k:_stamp(v) for k,v in receipt['scheduled_kickoffs'].items()}
    if set(tips)!={game(p['game']) for p in pool.values()} or any(capture>=t for t in tips.values()):
        raise ValueError('Invalid full-contest chronology')
    digest=_digest(raw)
    scope='recovered'
    if evidence is not None:
        if (evidence.get('receipt_sha256')!=digest or not _required_text(evidence.get('source'))
                or not _required_text(evidence.get('record_id'))
                or evidence.get('provenance_verified') is not True
                or not capture<=_stamp(evidence['observed_at'])<min(tips.values())):
            raise ValueError('Independent receipt evidence mismatch or late observation')
        scope='timed' if capture>=DECLARED else 'predeclaration'
    predictions={}; gsis=set(); incoherent=Counter()
    for r in receipt['projections']:
        pid=r['id']; p=pool.get(pid)
        if (p is None or pid in predictions or status[pid]!='forecast' or p['issues']
                or p['status']=='out' or r['position'] not in ('RB','WR','TE')
                or p['positions'][0]!=r['position'] or team(p['team'])!=r['team']
                or game(p['game'])!=r['game'] or not _close(p['targets'],r['daily_targets'])
                or not _close(p['projection_fd'],r['daily_fd']) or p['daily_row']!=r['daily_row']):
            raise ValueError('Forecast does not match original exports')
        ident=r['identity']; gid=ident.get('gsis_id')
        if (not isinstance(gid,str) or not re.fullmatch(r'00-\d{7}',gid) or gid in gsis
                or not _required_text(ident.get('source')) or _stamp(ident['observed_at'])>capture):
            raise ValueError('Invalid frozen identity')
        gsis.add(gid)
        components=p['offensive_components']
        daily=_counts(dict(receptions=components.get('receptions'),
                           receiving_yards=components.get('receiving_yards'),
                           receiving_tds=components.get('receiving_td')),r['daily_targets'])
        variants={'daily':{**daily,'receiving_fd':_fd(daily),'any_receiving_td_probability':_prob(daily)}}
        if set(r['forecasts'])!=set(METHOD_PREFIXES):
            raise ValueError('Missing frozen comparison')
        for m,v in r['forecasts'].items():
            c=_counts(v,r['daily_targets'])
            if not _close(v.get('receiving_fd'),_fd(c)) or not _close(v.get('any_receiving_td_probability'),_prob(c)):
                raise ValueError('Frozen forecast arithmetic mismatch')
            variants[m]={**c,'receiving_fd':_fd(c),'any_receiving_td_probability':_prob(c)}
        # Independent component estimates can violate expected count constraints.
        # Retain exact values on common support; disclose rather than repair them.
        for label,v in variants.items():
            if not 0<=v['receiving_tds']<=v['receptions']<=r['daily_targets']:
                incoherent[label]+=1
        predictions[pid]=(r,variants)
    if set(predictions)!={pid for pid,s in status.items() if s=='forecast'}:
        raise ValueError('Frozen forecast support mismatch')
    if receipt['coverage']['contest_players']!=len(pool) or receipt['coverage']['predicted']!=len(predictions):
        raise ValueError('Receipt coverage mismatch')
    observed={}
    for a in actuals:
        pid=a['id']
        if pid in observed or pid not in pool:
            raise ValueError('Duplicate or unknown actual ID')
        observed[pid]=a
    counts=Counter()
    pairs=[]
    for pid,(r,forecasts) in predictions.items():
        a=observed.get(pid)
        if a is None:
            counts['unreported']+=1
            continue
        if (a.get('identity_verified') is not True or a.get('gsis_id')!=r['identity']['gsis_id']
                or a.get('team')!=r['team'] or a.get('game')!=r['game']):
            raise ValueError('Actual identity or game mismatch')
        if (a.get('final') is not True or not _required_text(a.get('source'))
                or _stamp(a['observed_at'])<=tips[r['game']]):
            counts['unverified_final']+=1
            continue
        if a.get('participation')!='played':
            counts['verified_dnp' if a.get('participation')=='did_not_play' else 'unknown_participation']+=1
            continue
        if not _num(a.get('offense_snaps')) or a['offense_snaps']<=0:
            counts['unknown_positive_snaps']+=1
            continue
        try:
            c=_counts(a,a.get('targets'),actual=True)
        except ValueError:
            counts['missing_or_invalid_components']+=1
            continue
        if a['targets']>a['offense_snaps']:
            counts['missing_or_invalid_components']+=1
            continue
        full_fd, full_provenance = _full_outcome(a, c)
        counts['paired']+=1
        pairs.append(dict(id=pid,gsis_id=a['gsis_id'],game=r['game'],position=r['position'],
                          actual={**c,'targets':a['targets'],'receiving_fd':_fd(c),
                                  'full_fd':full_fd,'full_fd_provenance':full_provenance},
                          daily_fd=r['daily_fd'],daily_targets=r['daily_targets'],forecasts=forecasts))
    return dict(schema='nfl-receiving-grade-v1',scope=scope,certified=False,contest_id=cid,
                season=season,week=week,single_game=receipt['single_game'],policy_sha256=hashes['policy'],
                receipt_sha256=digest,contest_players=len(pool),frozen_supported=len(predictions),
                outcome_coverage=dict(counts),incoherent_forecasts={m:incoherent[m] for m in METHODS},
                metrics=_metrics(pairs),full_fd_sensitivity=_full_sensitivity(pairs),pairs=pairs)


def _metrics(pairs):
    if not pairs:return {}
    report={}
    for m in METHODS:
        errs=[p['forecasts'][m]['receiving_fd']-p['actual']['receiving_fd'] for p in pairs]
        report[m]=dict(n=len(pairs),subtotal_mae=mean(map(abs,errs)),subtotal_bias=mean(errs),
                       td_brier=mean((p['forecasts'][m]['any_receiving_td_probability']-int(p['actual']['receiving_tds']>0))**2 for p in pairs),
                       **{k+'_mae':mean(abs(p['forecasts'][m][k]-p['actual'][k]) for p in pairs) for k in FIELDS})
    report['shared_targets']=dict(mae=mean(abs(p['daily_targets']-p['actual']['targets']) for p in pairs))
    return report


def aggregate_grades(grades):
    """One capture per season/week/format; do not pool overlapping contests.

    Separate policy hashes and provenance scopes. Fixed exploratory review
    threshold: four distinct weeks and 100 common pairs; never promotion.
    """
    streams={};seen=set()
    for g in grades:
        if g.get('schema')!='nfl-receiving-grade-v1':raise ValueError('Wrong grade schema')
        key=(g['season'],g['week'],g['single_game'],g['policy_sha256'],g['scope'])
        if key in seen:raise ValueError('Choose one capture per week, format, policy and scope')
        seen.add(key)
        streams.setdefault((g['season'],g['single_game'],g['policy_sha256'],g['scope']),[]).append(g)
    out=[]
    for key,group in streams.items():
        eligible=[g for g in group if g['pairs']]
        pairs=[p for g in eligible for p in g['pairs']]
        n=len(pairs);weeks=len(eligible);metrics=_metrics(pairs)
        weekly={}
        for m in METHODS:
            if weeks:
                weekly[m]=dict(equal_week_mae=mean(g['metrics'][m]['subtotal_mae'] for g in eligible),
                    equal_week_brier=mean(g['metrics'][m]['td_brier'] for g in eligible),
                    improved_weeks=sum(g['metrics'][m]['subtotal_mae']<g['metrics']['history_direct']['subtotal_mae'] for g in eligible))
        decision='exploratory_only' if key[3]!='timed' else 'insufficient_prospective_evidence'
        if key[3]=='timed' and weeks>=4 and n>=100:decision='needs_independent_validation'
        out.append(dict(season=key[0],single_game=key[1],policy_sha256=key[2],scope=key[3],
                        weeks=weeks,paired_players=n,metrics=metrics,weekly=weekly,review_status=decision))
    return out


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('receipt','contest','daily','actuals','output'):
        p.add_argument('--'+arg,type=Path,required=True)
    p.add_argument('--evidence',type=Path)
    a=p.parse_args()
    result=grade_receiving(a.receipt.read_bytes(),a.contest.read_bytes(),a.daily.read_bytes(),
                           json.loads(a.actuals.read_text()),evidence=json.loads(a.evidence.read_text()) if a.evidence else None)
    a.output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')

if __name__=='__main__':main()
