"""Explain changes between consecutive full-pool research checkpoints."""
import pandas as pd
from model import is_single_game, roster_slots
from slate_import import matchup_key

IDENTITY = ['fanduel_name','team','game','salary','roster_eligibility']
DECISIONS = ['eligible','prelock_status','prelock_starter','prelock_role','confidence']
NUMERIC = ['adjusted_minutes','adjusted_fd_points','ceiling_fd_points']


def compare_checkpoints(previous, current):
    """Compare all contest rows, not just players in the current candidates.

    Any numeric change is retained (rounded only for display). Metadata churn
    cannot be mistaken for a player change. This is advisory, not a cache key
    or a replacement for full optimization or the final injury review.
    """
    identity = [*IDENTITY]
    if is_single_game(previous) or is_single_game(current):
        identity.extend(('contest_format', 'mvp_salary'))
    for frame in (previous,current):
        if not {'fanduel_id',*identity,*DECISIONS,*NUMERIC[:2]} <= set(frame):
            raise ValueError('Complete reviewed pools required.')
        if frame.fanduel_id.isna().any() or not frame.fanduel_id.is_unique:
            raise ValueError('Unique player IDs required.')
    old = previous.set_index('fanduel_id')
    new = current.set_index('fanduel_id')
    if set(old.index) != set(new.index):
        raise ValueError('Checkpoint player pools differ.')
    rows = []
    for player in sorted(new.index):
        before, after = old.loc[player], new.loc[player]
        reasons = []
        for field in identity:
            a,b = before[field],after[field]
            if field == 'game':
                a,b = matchup_key(a),matchup_key(b)
            if str(a) != str(b):
                raise ValueError('Contest identity or eligibility schema changed.')
        for field in DECISIONS:
            a,b = before[field],after[field]
            if str(a if pd.notna(a) else '') != str(b if pd.notna(b) else ''):
                reasons.append(field)
        deltas = {}
        for field in NUMERIC:
            a = pd.to_numeric(before.get(field),errors='coerce')
            b = pd.to_numeric(after.get(field),errors='coerce')
            if pd.isna(a) and pd.isna(b):
                continue
            if pd.isna(a) or pd.isna(b):
                reasons.append(field + ' coverage')
                continue
            if a != b:
                reasons.append(field)
                deltas[field] = float(b-a)
        if reasons:
            rows.append(dict(fanduel_id=player,player=after.fanduel_name,
                             changes='; '.join(reasons),previous_status=before.prelock_status,
                             current_status=after.prelock_status,previous_eligible=before.eligible,
                             current_eligible=after.eligible,
                             minutes_delta=deltas.get('adjusted_minutes'),
                             fd_delta=deltas.get('adjusted_fd_points'),
                             ceiling_delta=deltas.get('ceiling_fd_points')))
    return pd.DataFrame(rows,columns=['fanduel_id','player','changes','previous_status','current_status',
                                      'previous_eligible','current_eligible','minutes_delta','fd_delta','ceiling_delta'])


# These cover the optimizer constraints, objective, emitted player values and
# current status/role warnings. Source metadata remains independently reviewed.
CANDIDATE_FIELDS = ('fanduel_id', *IDENTITY, *DECISIONS, 'adjusted_minutes',
                    'adjusted_fd_points', 'minutes_method', 'injury_flag',
                    'research_attention', 'prelock_change')


def candidate_fingerprint(pool, scope, overlap, exclude, objective, *, number=4):
    """Exact solver-input identity; no rounding, player filtering or tolerance."""
    import hashlib
    import json
    if objective not in ('adjusted_fd_points', 'gpp_objective'):
        raise ValueError('Unknown candidate objective.')
    fields = list(dict.fromkeys((*CANDIDATE_FIELDS, objective)))
    if is_single_game(pool):
        fields.extend(('contest_format', 'mvp_salary'))
    if is_single_game(pool) or number != 4:
        scope = (*scope, number)
    # Optional solver gates must also invalidate saved candidates. Preserve
    # the distinction between an absent field and a present, false/blank one.
    for field in ('ceiling_fd_points', 'ceiling_delivery_hold', 'questionable_hold', 'daily_salary_state', 'daily_salary'):
        if field in pool and field not in fields:
            fields.append(field)
    if 'fallback_projection_applied' in pool and pool.fallback_projection_applied.eq(True).any():
        fields.extend(field for field in ('fallback_projection_applied', 'fallback_method') if field in pool)
    if not set(fields) <= set(pool):
        raise ValueError('Complete candidate inputs required.')
    if pool.fanduel_id.isna().any() or not pool.fanduel_id.is_unique:
        raise ValueError('Candidate identity requires distinct player IDs.')
    values = pool[fields].sort_values('fanduel_id', kind='stable')
    header = json.dumps([list(scope), overlap, bool(exclude), objective, fields],
                        separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256((header + '\n' + values.to_csv(index=False)).encode()).hexdigest()


def can_reuse_candidates(result, pool=None, *, number=4):
    """Only a complete, proven-optimal portfolio and distinct rival may be reused."""
    lineups, comparison, alternative = result
    if lineups.empty or comparison.empty or alternative.empty:
        return False
    slots = roster_slots(pd.DataFrame() if pool is None else pool)
    size = len(slots)
    labels = set(range(1, number + 1))
    if (set(lineups.lineup) != labels
            or len(lineups) != number * size or len(alternative) != size
            or not lineups.groupby('lineup').fanduel_id.nunique().eq(size).all()
            or alternative.fanduel_id.nunique() != size
            or not lineups.solver_optimal.all() or not alternative.solver_optimal.all()
            or not lineups.team_rules_verified.all() or not alternative.team_rules_verified.all()
            or set(comparison['Lineup']) != labels
            or not comparison['Alternative proven optimal'].all()):
        return False
    if pool is not None and is_single_game(pool):
        return (tuple(alternative.slot) == tuple(slots)
                and all(tuple(roster.slot) == tuple(slots) for _, roster in lineups.groupby('lineup')))
    return True


def compare_portfolio_exposure(previous_pool, current_pool, previous_lineups, current_lineups, *, number=4):
    """Explain exposure changes between complete portfolios, without inventing causality.

    Compare exact contest identities, and count roster sets rather than slot changes.
    A falling projection or eligibility change is observed evidence, not proof that
    it caused a solver choice. Same-score changes may reflect other constraints,
    alternative combinations or ties. This does not modify candidate scores.
    """
    changes = compare_checkpoints(previous_pool, current_pool).set_index('fanduel_id')
    old = previous_pool.set_index('fanduel_id')
    new = current_pool.set_index('fanduel_id')
    size = len(roster_slots(current_pool))
    def exposure(lineups):
        if not {'lineup','fanduel_id'} <= set(lineups):
            raise ValueError('Complete portfolios required.')
        if (set(lineups.lineup) != set(range(1, number + 1)) or len(lineups) != number * size
                or not lineups.groupby('lineup').fanduel_id.nunique().eq(size).all()
                or not lineups.fanduel_id.isin(new.index).all()):
            raise ValueError('Require complete contest lineups for the same portfolio size.')
        return lineups.fanduel_id.value_counts()
    before, after = exposure(previous_lineups), exposure(current_lineups)
    rows=[]
    for pid in sorted(set(before.index)|set(after.index)):
        a,b=int(before.get(pid,0)),int(after.get(pid,0))
        if a==b:
            continue
        prev,cur=old.loc[pid],new.loc[pid]
        points=pd.to_numeric(pd.Series([prev.adjusted_fd_points,cur.adjusted_fd_points]),errors='coerce')
        minutes=pd.to_numeric(pd.Series([prev.adjusted_minutes,cur.adjusted_minutes]),errors='coerce')
        if str(cur.eligible).lower()!='true':
            evidence='Currently ineligible'
        elif str(prev.eligible).lower()!='true':
            evidence='Previously ineligible'
        elif points.isna().any():
            evidence='Projection coverage changed or missing'
        elif points.iloc[1]<points.iloc[0]:
            evidence='Own projection fell'
        elif points.iloc[1]>points.iloc[0]:
            evidence='Own projection rose'
        else:
            evidence='Own projection unchanged; compare alternatives, constraints and ties'
        rows.append(dict(fanduel_id=pid,player=cur.fanduel_name,previous_exposure=a,
                         current_exposure=b,exposure_delta=b-a,previous_fd=points.iloc[0],
                         current_fd=points.iloc[1],fd_delta=points.iloc[1]-points.iloc[0],
                         minutes_delta=minutes.iloc[1]-minutes.iloc[0],observed_evidence=evidence,
                         checkpoint_changes=changes.loc[pid,'changes'] if pid in changes.index else 'None'))
    columns=['fanduel_id','player','previous_exposure','current_exposure','exposure_delta',
             'previous_fd','current_fd','fd_delta','minutes_delta','observed_evidence','checkpoint_changes']
    return pd.DataFrame(rows,columns=columns).sort_values(['exposure_delta','fanduel_id'])
