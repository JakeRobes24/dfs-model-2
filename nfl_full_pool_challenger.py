"""Exact mean-point NFL full-pool challenger, research only.

No payout model, ownership, simulated ceiling, official status certification,
entry submission or production scoring changes. Use original reviewed inputs.
"""
from collections import Counter
from math import isfinite
from time import monotonic

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from nfl_reviewed_candidates import compare_reviewed_nfl
from nfl_projection_review import stamp
from nfl_roster_evidence import ROSTER_SELECTABLE
from nfl_workload_scenarios import compare_mvp_assignments
from slate_execution import POLICY

CLASSIC = {'QB':1,'RB':2,'WR':3,'TE':1,'FLEX':1,'DEF':1}
SINGLE = {'MVP':1,'FLEX':5}
SETTINGS = POLICY['NFL']


def _finite(v):
    return type(v) in (int,float) and isfinite(v)


def _check_pool(report,single_game,*,held=(),pre_report_provisional=False):
    rows=report['accepted_players']
    ids=[r['player_id'] for r in rows]
    if ((not held and not pre_report_provisional and (not report['ready'] or report['unresolved'])) or not rows or
            len(rows)!=report['eligible_players']-len(held) or len(ids)!=len(set(ids))):
        raise ValueError('Complete reviewed eligible pool required')
    cutoff=stamp(report['cutoff_utc'])
    for r in rows:
        if (r['contest_id']!=report['contest_id'] or r['slate_date']!=report['slate_date']
                or r['status'] in {'out','inactive','suspended','ir'}
                or type(r['salary']) is not int or r['salary']<=0
                or not _finite(r['projection_fd']) or not -30<=r['projection_fd']<=150
                or stamp(r['asof_utc'])>cutoff):
            raise ValueError('Invalid reviewed player')
        if single_game:
            if (set(r['roster_eligibility'])!={'MVP - 1.5X POINTS','ANYFLEX'}
                    or type(r.get('mvp_salary')) is not int or 2*r['mvp_salary']!=3*r['salary']):
                raise ValueError('Invalid single-game pricing or eligibility')
        else:
            pos=set(r['positions']); allowed=set(r['roster_eligibility'])
            if len(pos)!=1 or not pos<=set(CLASSIC)-{'FLEX'} or not pos<=allowed or not allowed<=pos|({'FLEX'} if pos&{'RB','WR','TE'} else set()):
                raise ValueError('Invalid classic eligibility')
    if single_game and (len({r['game'] for r in rows})!=1 or len({r['team'] for r in rows})>2
                        or (not held and not pre_report_provisional and len({r['team'] for r in rows})!=2)):
        raise ValueError('Single-game pool must contain both teams in one game')
    return sorted(rows,key=lambda r:r['player_id'])


def reviewed_mean_effects(result):
    """Trace original-export projection reviews through accepted scores and solver seats."""
    report = result['review']
    review = report['reviewed_gap_evidence']
    accepted = {row['player_id']: row for row in report['accepted_players']}
    held = {row['player_id']: row['reason'] for row in report['unresolved']}
    slots = {}
    for candidate in result['candidates']:
        for entry in candidate['entries']:
            slots.setdefault(entry['id'], []).append((candidate['candidate_id'], entry['slot']))
    effects = []
    for pid, row in review['rows'].items():
        score = accepted.get(pid)
        original = row.get('baseline_review', {}).get('daily_fd')
        reviewed_value = row.get('reviewed_baseline_fd') if original is not None else row['reviewed_gap_fd']
        applied = bool(score and score['score_origin'] in {'reviewed_independent_mean_gap',
                                                          'reviewed_independent_mean_baseline',
                                                          'reviewed_published_projection_gap',
                                                          'reviewed_published_projection_baseline',
                                                          'candidate_role_supported_projection_baseline',
                                                          'candidate_role_supported_projection_gap'})
        if applied and (score['projection_fd'] != reviewed_value or
                        set(score['score_source_record_ids']) != {r['source_record_id'] for r in row['source_records']}):
            raise ValueError('Native NFL reviewed score does not reconcile to the reviewed projection evidence')
        seats = [dict(candidate_id=candidate, slot=slot,
                      objective_fd=score['projection_fd'] * (1.5 if slot == 'MVP' else 1))
                 for candidate, slot in slots.get(pid, [])] if applied else []
        if applied and row['decision'] == 'candidate_bounded_role_review':
            semantic = {'native_mean_fd': None, 'native_role_supported_fd': score['projection_fd']}
        elif applied and score['score_origin'].startswith(('reviewed_published_projection_',
                                                           'candidate_role_supported_projection_')):
            semantic = {'native_mean_fd': None, 'native_published_projection_fd': score['projection_fd']}
        else:
            semantic = {'native_mean_fd': score['projection_fd'] if applied else None}
        effects.append(dict(player_id=pid, mean_review=row['decision'], source_records=row['source_records'],
                            original_daily_fd=original, reviewed_gap_fd=row['reviewed_gap_fd'],
                            reviewed_baseline_fd=row.get('reviewed_baseline_fd'),
                            delta_fd=reviewed_value-original if applied and original is not None else None,
                            applied_to_score=applied, **semantic,
                            native_hold=held.get(pid), optimizer_seats=seats))
    return dict(players=effects, rejected_evidence=review['rejected_evidence'])


def _problem(rows,single_game,cap,prior,overlap,excluded,*,required_flex=None,fixed=None):
    slots=SINGLE if single_game else CLASSIC
    fixed = fixed or {}
    variables=[]
    for i,r in enumerate(rows):
        if r['player_id'] in excluded:continue
        for s in slots:
            if not single_game and s not in r['roster_eligibility']:continue
            if r['player_id'] in fixed and s != fixed[r['player_id']]:continue
            m=1.5 if s=='MVP' else 1
            variables.append((i,s,r['mvp_salary'] if s=='MVP' else r['salary'],m*r['projection_fd']))
    if not variables:return None
    ri=[];ci=[];vals=[];lower=[];upper=[]
    def add(indices,lo,hi,coeff=None):
        j=len(lower);lower.append(lo);upper.append(hi)
        for k in indices:
            ri.append(j);ci.append(k);vals.append(1. if coeff is None else coeff(k))
    for s,count in slots.items():
        add([j for j,v in enumerate(variables) if v[1]==s],count,count)
    for i in range(len(rows)):
        add([j for j,v in enumerate(variables) if v[0]==i],int(rows[i]['player_id'] in fixed),1)
    add(range(len(variables)),0,cap,lambda j:variables[j][2])
    for t in sorted({r['team'] for r in rows}):
        add([j for j,v in enumerate(variables) if rows[v[0]]['team']==t],1 if single_game else 0,5 if single_game else 4)
    if required_flex is not None:
        add([j for j,(i,slot,_,_) in enumerate(variables)
             if slot=='FLEX' and rows[i]['player_id']==required_flex],1,1)
    for previous in prior:
        add([j for j,v in enumerate(variables) if rows[v[0]]['player_id'] in previous],0,overlap)
    A=coo_matrix((vals,(ri,ci)),shape=(len(lower),len(variables))).tocsc()
    return variables,LinearConstraint(A,np.array(lower),np.array(upper))


def _solve(rows,single_game,cap,prior,overlap,excluded,seconds,*,required_flex=None,fixed=None):
    if seconds<=0:return dict(status='budget_exhausted')
    if fixed and (not set(fixed) <= {r['player_id'] for r in rows} or set(fixed) & excluded):
        raise ValueError('Every fixed NFL selection must be available in its original seat.')
    setup=_problem(rows,single_game,cap,prior,overlap,excluded,required_flex=required_flex,fixed=fixed)
    if setup is None:return dict(status='infeasible')
    variables, constraints=setup
    n=len(variables)
    result=milp(c=-np.array([v[3] for v in variables]),integrality=np.ones(n),
                bounds=Bounds(np.zeros(n),np.ones(n)),constraints=constraints,
                options={'time_limit':seconds,'mip_rel_gap':0.0})
    if result.status==2:return dict(status='infeasible')
    if result.x is None:return dict(status='no_solution',solver_status=int(result.status))
    if result.status not in (0,1):return dict(status='solver_error',solver_status=int(result.status))
    if not np.isfinite(result.x).all() or not np.allclose(result.x,np.rint(result.x),atol=1e-6,rtol=0):
        return dict(status='invalid_incumbent')
    selected=[v for v,x in zip(variables,result.x) if x>.5]
    chosen=[rows[v[0]] for v in selected]
    ids=[r['player_id'] for r in chosen]
    salary=sum(v[2] for v in selected); score=sum(v[3] for v in selected)
    count=Counter(v[1] for v in selected); clubs=Counter(r['team'] for r in chosen)
    actual={rows[i]['player_id']:slot for i,slot,_,_ in selected}
    if (count!=Counter(SINGLE if single_game else CLASSIC) or len(ids)!=len(set(ids))
            or any(actual.get(pid)!=slot for pid,slot in (fixed or {}).items())
            or (required_flex is not None and not any(s=='FLEX' and rows[i]['player_id']==required_flex
                                                   for i,s,_,_ in selected))
            or salary>cap or set(ids)&excluded or any(len(set(ids)&p)>overlap for p in prior)
            or (single_game and len(clubs)!=2)
            or (not single_game and (len(clubs)<3 or max(clubs.values())>4))):
        raise RuntimeError('Independent solution validation failed')
    entries=[];counts=Counter()
    for i,s,_,_ in selected:
        counts[s]+=1
        label=s+str(counts[s]) if not single_game and s in ('RB','WR') else s
        entries.append(dict(slot=label,id=rows[i]['player_id']))
    if single_game:
        mvp=next(e['id'] for e in entries if e['slot']=='MVP')
        options=compare_mvp_assignments(rows,ids,{r['player_id']:r['projection_fd'] for r in rows},salary_cap=cap)
        match=next((x for x in options if x['mvp']==mvp),None)
        if match is None or match['salary']!=salary or abs(match['projected_fd']-score)>1e-7:
            raise RuntimeError('Independent MVP validation failed')
    return dict(status='optimal' if result.status==0 else 'feasible_not_proven_optimal',
                entries=entries,player_ids=ids,salary=salary,projected_fd=score,
                mip_gap=float(result.mip_gap) if getattr(result,'mip_gap',None) is not None and isfinite(result.mip_gap) else None)


def review_flex_inclusions(rows, salary_cap, baseline, focus_ids, *, deadline):
    """Measure the whole-roster mean cost of requiring each single-game FLEX.

    A proven gap is the player's additional FD points needed for this best
    forced roster to tie the original optimum, holding all other scores fixed.
    """
    valid = {r['player_id'] for r in rows}
    results = []
    for pid in focus_ids:
        if pid not in valid:
            results.append(dict(required_flex_id=pid, status='not_in_reviewed_pool'))
            continue
        forced = _solve(rows,True,salary_cap,[],5,set(),deadline-monotonic(),required_flex=pid)
        proven = forced['status']==baseline['status']=='optimal'
        if 'entries' in forced:
            forced['removed_ids'] = sorted(set(baseline['player_ids'])-set(forced['player_ids']))
            forced['added_ids'] = sorted(set(forced['player_ids'])-set(baseline['player_ids']))
            if proven:
                forced['mean_point_cost'] = max(0., baseline['projected_fd']-forced['projected_fd'])
        results.append(dict(required_flex_id=pid, cost_proven=proven, **forced))
    return results


def optimize_reviewed_nfl(contest_raw,daily_raw,*,contest_id,single_game,slate_date,
                          cutoff_utc,daily_capture,evidence,salary_cap,number=SETTINGS['lineup_challenger_count'],
                          max_overlap=None,time_budget_seconds=SETTINGS['review_solver_seconds'],challenge_each=True,
                          game_day_roster_evidence=None, focus_flex_ids=None,
                          reviewed_projection_evidence=None, scoped_missing_score_ids=None,
                          verified_snapshot_aliases=False, confirmed_active_scope=False,
                          pre_report_provisional=False, work_deadline=None, prior_verified_solve=None):
    """Generate sequential distinct mean-point alternatives and exclusion tests.

    No arbitrary exposure caps by default beyond distinct player sets. The
    optional overlap is a caller constraint, not evidence of optimal diversity.
    Supply game-day evidence to exclude confirmed inactives and require explicit
    activity on the remaining eligible players. Challenge each first-roster
    player by re-solving the entire eligible pool
    with that player excluded. Report unknown or infeasible honestly.
    The optional scoped run holds only explicitly named, confirmed-active
    missing-score gaps. It preserves the incomplete full-pool review.
    The confirmed-active scope can still compare scored players when other
    players or games await official reports. Every unresolved row stays held.
    """
    if type(confirmed_active_scope) is not bool or type(pre_report_provisional) is not bool:
        raise ValueError('NFL provisional scopes must be explicitly enabled or disabled')
    if pre_report_provisional and (confirmed_active_scope or scoped_missing_score_ids is not None):
        raise ValueError('Choose one NFL provisional scope for the current availability phase')
    if confirmed_active_scope and (game_day_roster_evidence is None or scoped_missing_score_ids is not None):
        raise ValueError('Confirmed-active scope requires game-day evidence and its own review scope')
    if focus_flex_ids is None:
        focus_flex_ids = []
    if (not isinstance(focus_flex_ids,list) or len(focus_flex_ids)>8
            or any(not isinstance(p,str) or not p.startswith(str(contest_id)+'-') or
                   not p.rsplit('-',1)[-1].isdigit() for p in focus_flex_ids)
            or len(set(focus_flex_ids))!=len(focus_flex_ids) or (focus_flex_ids and not single_game)):
        raise ValueError('Supply up to eight unique exact single-game FLEX focus IDs')
    size=6 if single_game else 9
    overlap=SETTINGS['single_game_max_overlap' if single_game else 'classic_max_overlap'] if max_overlap is None else max_overlap
    if (type(number) is not int or not 1<=number<=20 or type(overlap) is not int or not 0<=overlap<size
            or not _finite(time_budget_seconds) or time_budget_seconds<=0):
        raise ValueError('Invalid candidate or solve budget')
    report=compare_reviewed_nfl(contest_raw,daily_raw,contest_id=contest_id,single_game=single_game,
        slate_date=slate_date,cutoff_utc=cutoff_utc,daily_capture=daily_capture,evidence=evidence,
        candidates=[],salary_cap=salary_cap,review_only=True,
        game_day_roster_evidence=game_day_roster_evidence,
        reviewed_projection_evidence=reviewed_projection_evidence,
        verified_snapshot_aliases=verified_snapshot_aliases,pre_report_provisional=pre_report_provisional)
    out=dict(review=report,format='NFL_SINGLE' if single_game else 'NFL_MAIN',objective='mean_fd',
             candidates=[],exclusion_challenges=[],flex_inclusions=[],certified=False,
             warning='Mean-point research challenger only; no official availability, ownership or payout certification.')
    out['execution_settings'] = dict(number=number, max_overlap=overlap,
                                     time_budget_seconds=time_budget_seconds, challenge_each=challenge_each,
                                     roster_evidence_supplied=game_day_roster_evidence is not None,
                                     focus_flex_ids=list(focus_flex_ids))
    held = ()
    if pre_report_provisional:
        holds = {row['player_id']: row['reason'] for row in report['unresolved']}
        held = sorted(holds)
        out['execution_settings']['pre_report_provisional'] = True
        has_reviewed_means = any(row['score_origin'].startswith(('reviewed_independent_mean_', 'reviewed_published_projection_', 'candidate_role_supported_projection_'))
                                 for row in report['accepted_players'])
        out['scoped_fallback'] = dict(reason='pre_report_reviewed_means' if has_reviewed_means else 'pre_report_daily_only', held_ids=held,
                                     held_reasons=dict(Counter(holds.values())), full_pool_review_ready=False,
                                     official_availability_pending=any(r['availability_phase'] == 'provisional_pending'
                                                                       for r in report['accepted_players']))
        out['warning'] = ('Provisional lineups with reviewed independent projections. ' if has_reviewed_means
                          else 'Provisional DAILY lineups. ')
        out['warning'] += 'Pending players require official review in their own game before lock.'
    if confirmed_active_scope:
        out['execution_settings']['confirmed_active_scope'] = True
    if confirmed_active_scope and not report['ready']:
        active = {row['player_id'] for row in report['roster_review']['rows']
                  if row['decision'] in ROSTER_SELECTABLE}
        if report['accepted_players'] and all(row['player_id'] in active for row in report['accepted_players']):
            holds = {row['player_id']: row['reason'] for row in report['unresolved']}
            held = sorted(holds)
            if held:
                out['scoped_fallback'] = dict(held_ids=held, held_reasons=dict(Counter(holds.values())),
                                              reason='confirmed_active_scored_pool', full_pool_review_ready=False)
                out['warning'] = 'Provisional comparison among confirmed active players and verified team defenses with reviewed scores.'
    elif scoped_missing_score_ids is not None:
        if (not isinstance(scoped_missing_score_ids, list) or not scoped_missing_score_ids
                or any(not isinstance(pid, str) for pid in scoped_missing_score_ids)
                or len(set(scoped_missing_score_ids)) != len(scoped_missing_score_ids)):
            raise ValueError('Scoped NFL fallback requires a unique, explicit list of missing-score IDs')
        if report['ready']:
            raise ValueError('The complete NFL pool has no missing-score holds to scope')
        unresolved = {row['player_id']: row['reason'] for row in report['unresolved']}
        roster = report['roster_review'] or {}
        active = {r['player_id'] for r in roster.get('rows', []) if r['decision'] == 'confirmed_active'}
        scored_scope = {r['player_id'] for r in roster.get('rows', []) if r['decision'] in ROSTER_SELECTABLE}
        approved = set(scoped_missing_score_ids)
        if (unresolved.keys() == approved and approved <= active and report['accepted_players']
                and all(reason == 'missing_reviewed_score' for reason in unresolved.values())
                and all(r['player_id'] in scored_scope for r in report['accepted_players'])):
            held = sorted(approved)
            out['scoped_fallback'] = dict(held_ids=held, reason='confirmed_active_missing_reviewed_scores',
                                          full_pool_review_ready=False)
            out['warning'] = 'Scoped mean-point research only. The complete pool is still unresolved.'
    if not report['ready'] and not held and not pre_report_provisional:
        out['status']='blocked_by_incomplete_review'
        return out
    scoped = bool(held or pre_report_provisional)
    rows = report['accepted_players']
    if scoped and (len(rows)<size or (single_game and len({r['team'] for r in rows})<2)):
        out['status'] = 'scoped_partial_pool_no_solution'
        out['stopped_reason'] = ('insufficient_pre_report_scored_pool' if pre_report_provisional else
                                 'insufficient_confirmed_active_scored_pool')
        return out
    rows=_check_pool(report,single_game,held=held,pre_report_provisional=pre_report_provisional)
    if prior_verified_solve is not None:
        previous = prior_verified_solve
        # Every review and ownership/provenance field must still agree after
        # current scoring. Only the comparison clocks themselves are ignored.
        def state(value):
            return {**value, 'cutoff_utc': None, 'source_review': {
                **value['source_review'], 'cutoff_utc': None}}

        candidates = previous['candidates']
        exclusions = previous['exclusion_challenges']
        if (not focus_flex_ids and previous['execution_settings'] == out['execution_settings']
                and state(previous['review']) == state(report)
                and len(candidates) == number and all(c['status'] == 'optimal' for c in candidates)
                and (not challenge_each or len(exclusions) == size and all(
                     r['status'] in {'optimal', 'infeasible'} for r in exclusions))
                and (work_deadline is None or monotonic() < work_deadline)):
            out.update(status=previous['status'], candidates=candidates, exclusion_challenges=exclusions,
                       exposure_counts=previous['exposure_counts'],
                       solver_reuse=dict(disposition='same_current_review_revalidated',
                                         predecessor_cutoff=previous['review']['cutoff_utc'],
                                         current_cutoff=cutoff_utc, solver_executed=False))
            return out
    deadline=monotonic()+time_budget_seconds
    if work_deadline is not None:
        deadline = min(deadline, work_deadline)
    prior=[]
    for i in range(number):
        result=_solve(rows,single_game,salary_cap,prior,overlap,set(),deadline-monotonic())
        if 'entries' not in result:
            out['stopped_reason']=result['status'];break
        out['candidates'].append(dict(candidate_id=f'candidate_{i+1}',**result))
        prior.append(set(result['player_ids']))
    out['status'] = ('scoped_partial_pool' if prior else 'scoped_partial_pool_no_solution') if scoped else (
        'complete' if len(prior) == number else 'partial')
    if prior and challenge_each:
        best=out['candidates'][0]
        for pid in best['player_ids']:
            result=_solve(rows,single_game,salary_cap,[],overlap,{pid},deadline-monotonic())
            if 'entries' in result:
                result['removed_ids']=sorted(prior[0]-set(result['player_ids']))
                result['added_ids']=sorted(set(result['player_ids'])-prior[0])
                result['mean_point_cost']=best['projected_fd']-result['projected_fd']
                result['cost_proven']=best['status']==result['status']=='optimal'
            out['exclusion_challenges'].append(dict(excluded_id=pid,**result))
    if prior and focus_flex_ids:
        out['flex_inclusions'] = review_flex_inclusions(
            rows,salary_cap,out['candidates'][0],focus_flex_ids,deadline=deadline)
    out['exposure_counts']=dict(Counter(pid for r in out['candidates'] for pid in r['player_ids']))
    return out
