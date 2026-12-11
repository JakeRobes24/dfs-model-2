"""Grade saved shared NBA simulation draws without rerunning the simulator."""
from hashlib import sha256
import json
from statistics import mean

import numpy as np
import pandas as pd

from nba_simulation_evidence import recover_draw_archive
from nba_simulation import simulation_roster_columns
from slate_execution import checkpoint_key


def grade_saved_simulation(execution, pool, actuals, *, slate, contest):
    manifest,files=execution
    if checkpoint_key(execution)!=f'NBA/{slate.isoformat()}/{contest}':
        raise ValueError('Simulation checkpoint must match the selected NBA contest and date')
    needed={'nba_simulation.json','nba_simulation_draws.npz','nba_simulation_evidence.json',
            'nba_simulation_training.csv','nba_simulation_pairs.csv'}
    if not needed<=set(files):
        raise ValueError('Exact saved simulation evidence is unavailable')
    meta=json.loads(files['nba_simulation_evidence.json'])
    hashes=meta.get('files',{})
    if meta.get('schema')!=1 or set(hashes)!=needed-{'nba_simulation_evidence.json'} or any(
            sha256(files[k]).hexdigest()!=v for k,v in hashes.items()):
        raise ValueError('Simulation evidence fingerprints disagree')
    receipt=json.loads(files['nba_simulation.json'])
    if receipt.get('contest')!=str(contest) or receipt.get('slate_date')!=slate.isoformat():
        raise ValueError('Simulation receipt scope mismatch')
    if receipt.get('timing')!='before_scheduled_tip' or receipt.get('conditional_on_playing') is not True:
        raise ValueError('Only recorded pre-tip, conditional-playing simulations are eligible')
    players=pd.DataFrame(receipt['players'])
    fields=['adjusted_minutes','adjusted_fd_points']
    if not {'fanduel_id',*fields}<=set(pool) or not pool.fanduel_id.is_unique:
        raise ValueError('Require the original reviewed pool')
    frozen=players.merge(pool[['fanduel_id',*fields]],on='fanduel_id',how='left',
                         validate='many_to_one',suffixes=('_receipt','_pool'))
    for field in fields:
        left=pd.to_numeric(frozen[field+'_receipt'],errors='coerce')
        right=pd.to_numeric(frozen[field+'_pool'],errors='coerce')
        if not np.isfinite(left).all() or not np.isfinite(right).all() or not np.allclose(
                left,right,rtol=0,atol=1e-8):
            raise ValueError('Simulation projections differ from selected archived pool')
    draws=recover_draw_archive(files['nba_simulation.json'],files['nba_simulation_draws.npz'])
    required={'fanduel_id','outcome','nba_source','nba_fd_points','nba_actual_minutes','actual_comparison'}
    if not required<=set(actuals) or not actuals.fanduel_id.is_unique:
        raise ValueError('Require unique official reviewed outcome rows')
    if not set(actuals.fanduel_id)<=set(pool.fanduel_id):
        raise ValueError('Outcome identities outside selected contest pool')
    observed=actuals.set_index('fanduel_id')
    rosters=players[simulation_roster_columns(players)]
    totals=draws._lineup_totals(rosters)
    candidate_ranges=pd.DataFrame(receipt['ranges']).set_index('lineup')
    scores={};rows=[]
    for label,roster in rosters.groupby('lineup',sort=False):
        status=[]
        values=[]
        multipliers = roster.get('score_multiplier', pd.Series(1.0, index=roster.index))
        for pid, multiplier in zip(roster.fanduel_id, multipliers):
            if pid not in observed.index:
                status.append('missing outcome')
                continue
            r=observed.loc[pid]
            fp=pd.to_numeric(r.nba_fd_points,errors='coerce')
            minutes=pd.to_numeric(r.nba_actual_minutes,errors='coerce')
            if r.actual_comparison=='Differs':
                status.append('conflicting outcome')
            elif not isinstance(r.nba_source,str) or not r.nba_source.strip():
                status.append('unverified outcome')
            elif r.outcome=='Did not play':
                status.append('nonparticipant')
            elif r.outcome!='Played' or not np.isfinite(fp) or not np.isfinite(minutes) or not 0<minutes<=60:
                status.append('unresolved outcome')
            else:
                values.append(float(fp) * float(multiplier))
        lo,mid,hi=map(float,np.quantile(totals[label],[.1,.5,.9]))
        row=dict(lineup=label,p10=lo,p50=mid,p90=hi,reviewed_fd=float(candidate_ranges.loc[label,'reviewed_fd']),
                 actual=None,covered=None,interval_score=None,absolute_mean_error=None,
                 status='; '.join(sorted(set(status))) if status else 'complete played roster')
        if not status:
            y=sum(values); scores[label]=y
            row.update(actual=y,covered=bool(lo<=y<=hi),interval_score=hi-lo+10*max(lo-y,0)+10*max(y-hi,0),
                       absolute_mean_error=abs(y-row['reviewed_fd']))
        rows.append(row)
    pairs=[]
    for p in draws.compare_lineups(rosters).to_dict('records'):
        a,b=p['lineup'],p['alternative']
        if a not in scores or b not in scores:
            continue
        gap=scores[a]-scores[b]
        probability=p['lineup_ahead_share']+.5*p['tie_share']
        pairs.append(dict(**p,actual_gap=gap,brier=float((probability-float(gap>0))**2) if abs(gap)>1e-9 else None))
    complete=[r for r in rows if r['actual'] is not None]
    briers=[p['brier'] for p in pairs if p['brier'] is not None]
    summary=dict(candidate_count=len(rows),complete_played_candidates=len(complete),
                 excluded_candidates=len(rows)-len(complete),non_tied_complete_pairs=len(briers),
                 interval_coverage=mean(r['covered'] for r in complete) if complete else None,
                 mean_interval_score=mean(r['interval_score'] for r in complete) if complete else None,
                 pair_brier=mean(briers) if briers else None)
    # The maximum of a candidate group is only comparable on complete support.
    if len(complete)==len(rows):
        best=np.column_stack(list(totals.values())).max(axis=1)
        lo,hi=map(float,np.quantile(best,[.1,.9])); actual=max(scores.values())
        summary.update(best_candidate_actual=actual,best_candidate_p10=lo,best_candidate_p90=hi,
                       best_candidate_covered=bool(lo<=actual<=hi))
    return dict(schema=1,contest=str(contest),slate_date=slate.isoformat(),
                simulation_evidence_sha256=sha256(files['nba_simulation_evidence.json']).hexdigest(),
                summary=summary,lineups=rows,pairs=pairs,certified=False,
                warning='Recorded pre-tip timing is not independently authenticated. Conditional played roster evaluation only; shared candidates and pairs are not independent observations. No contest-field probabilities.')
