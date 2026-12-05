"""Read-only NFL forecast coverage diagnostic; no eligibility or scoring override."""
from collections import Counter
from math import isfinite
from nfl_daily_audit import audit_nfl_daily
from nfl_pass_rush_capture import FIELDS,DAILY,valid_counts

SALARY_ISSUES=frozenset(('daily_salary_missing','daily_salary_mismatch'))

def salary_only_candidate(player):
    """Research cohort only; an exact identity and complete components are required."""
    pos=player['positions'][0]
    issues=set(player['issues'])
    if (pos not in FIELDS or not issues or not issues<=SALARY_ISSUES
            or player['daily_row'] is None or player['status']=='out'):
        return False
    score=player['projection_fd']
    if type(score) not in (int,float) or not isfinite(score):return False
    return valid_counts({k:player['offensive_components'].get(DAILY[k]) for k in FIELDS[pos]},pos)

def coverage_report(contest_raw,daily_raw,receipt):
    a=audit_nfl_daily(contest_raw,daily_raw,contest_id=receipt['contest_id'],single_game=receipt['single_game'])
    if any(a[k+'_sha256']!=receipt['hashes'][k] for k in ('contest','daily')):
        raise ValueError('Original export hash mismatch')
    pool={p['player_id']:p for p in a['players']}
    statuses=receipt['player_status']
    if set(pool)!=set(statuses):raise ValueError('Incomplete contest coverage')
    if receipt['coverage']['contest_players']!=len(pool) or receipt['coverage']['predicted']!=sum(v=='forecast' for v in statuses.values()):
        raise ValueError('Coverage receipt mismatch')
    status_counts=Counter(statuses.values())
    by_pos={};detail=[];issue_groups=Counter();salary_candidates=[]
    for pid,p in pool.items():
        pos=p['positions'][0];state=statuses[pid]
        by_pos.setdefault(pos,Counter())[state]+=1
        if state=='unverified_daily':
            if not p['issues']:raise ValueError('DAILY abstention lacks a recorded issue')
            issue_groups['+'.join(sorted(p['issues']))]+=1
            candidate=salary_only_candidate(p)
            if candidate:salary_candidates.append(pid)
            detail.append(dict(id=pid,position=pos,issues=p['issues'],daily_row=p['daily_row'],
                               contest_salary=p['salary'],daily_salary=p['daily_salary'],salary_only_candidate=candidate))
    return dict(contest_id=receipt['contest_id'],single_game=receipt['single_game'],
                full_pool=len(pool),status_counts=dict(status_counts),
                by_position={k:dict(v) for k,v in by_pos.items()},
                daily_issue_groups=dict(issue_groups),salary_only_candidate_ids=salary_candidates,
                daily_abstentions=detail,warning='Diagnostic only. Salary-only candidates are not certified forecasts or permission to alter contest salary.')
