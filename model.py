"""DFS Model 2.0: auditable minutes consensus, confidence and legal FanDuel optimizer."""
import re
import unicodedata
from collections import Counter
from time import monotonic
import numpy as np
import pandas as pd
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import lil_matrix, vstack
from nba_classic_rules import canonical_teams, legal_team_counts, validate_team_roster, MAX_PER_TEAM

SLOTS = ['PG','SG','SF','PF','C','G/F','F/C','UTIL','UTIL']
SINGLE_GAME_SLOTS = ('MVP', 'UTIL', 'UTIL', 'UTIL', 'UTIL', 'UTIL')
SINGLE_GAME_MAX_PER_TEAM = 5


def is_single_game(pool):
    if 'contest_format' not in pool:
        return False
    formats = set(pool.contest_format)
    if formats == {'single_game'}:
        return True
    if formats <= {'classic'}:
        return False
    raise ValueError('Expected one supported NBA contest format.')


def roster_slots(pool):
    return list(SINGLE_GAME_SLOTS) if is_single_game(pool) else SLOTS.copy()


def slot_labels(pool):
    slots = roster_slots(pool)
    first_util = slots.index('UTIL')
    return tuple(slots[:first_util]) + tuple(f'UTIL {i}' for i in range(1, len(slots) - first_util + 1))


def slot_salary(player, slot):
    return player['mvp_salary' if slot == 'MVP' else 'salary']


def point_multiplier(slot):
    return 1.5 if slot == 'MVP' else 1.0


def roster_overlap_cap(pool, requested):
    return min(requested, len(SINGLE_GAME_SLOTS) - 1) if is_single_game(pool) else requested


def _single_game_teams(pool):
    from slate_import import matchup_key

    teams = canonical_teams(pool)
    if teams is None or 'game' not in pool:
        raise ValueError('Single-game NBA requires authoritative teams and matchup.')
    games = pool.game.map(matchup_key)
    if len(games.unique()) != 1 or any(team not in game.split('/') or len(set(game.split('/'))) != 2
                                     for team, game in zip(teams, games, strict=True)):
        raise ValueError('Expected one authoritative two-team NBA matchup.')
    return teams


def validate_roster_teams(pool, ids, *, require_teams=False):
    if not is_single_game(pool):
        return validate_team_roster(pool, ids, require_teams=require_teams)
    lookup = dict(zip(pool.fanduel_id, _single_game_teams(pool), strict=True))
    ids = list(ids)
    if len(ids) != len(SINGLE_GAME_SLOTS) or len(set(ids)) != len(ids) or not set(ids) <= lookup.keys():
        raise ValueError('Expected six unique players from the NBA single-game contest.')
    if len({lookup[pid] for pid in ids}) != 2:
        raise ValueError('Single-game NBA requires both teams and at most five players per team.')
    return True

def norm(s):
    return re.sub(r'[^a-z0-9]', '', unicodedata.normalize('NFKD', str(s)).encode('ascii','ignore').decode().lower())

def consensus(base, evidence=None, historical=None, min_sources=2):
    """Source columns: player,source,minutes,observed_at,independent_group; historical: player,season_mpg,last5_mpg,last10_mpg.
    Sources in same independent_group are counted once to avoid syndicated false consensus.
    Missing historical/source inputs are NOT fabricated. DAILY-only rows remain provisional.
    """
    d=base.copy();d['key']=d.fanduel_name.map(norm)
    e=pd.DataFrame(columns=['player','source','minutes','independent_group']) if evidence is None else evidence.copy()
    if len(e):
        from provider_identity import deduplicate_forecasts, provider_family

        e['key']=e.player.map(norm);e['minutes']=pd.to_numeric(e.minutes,errors='coerce')
        e=e[e.minutes.between(0,48)].copy()
        if 'independent_group' not in e:e['independent_group']=e.source
        e['independent_group']=e['independent_group'].fillna(e.source)
        e['independent_group']=e.source.map(provider_family).fillna(e.independent_group)
        if 'observed_at' in e:
            e=e.sort_values('observed_at').drop_duplicates(['key','independent_group'],keep='last')
        else:e=e.drop_duplicates(['key','independent_group'],keep='last')
        retained = []
        for _, group in e.assign(_position=range(len(e))).groupby('key', sort=False):
            distinct, _ = deduplicate_forecasts(group.to_dict('records'), signature=lambda row: row['minutes'])
            retained.extend(row['_position'] for row in distinct)
        e = e.iloc[sorted(retained)]
    h=pd.DataFrame(columns=['key','season_mpg','last5_mpg','last10_mpg']) if historical is None else historical.copy()
    if 'player' in h:h['key']=h.player.map(norm);h=h.drop_duplicates('key',keep='last')
    h=h.drop(columns=['player'],errors='ignore')
    d=d.merge(h,on='key',how='left')
    for col in ['season_mpg','last5_mpg','last10_mpg']:
        if col not in d:d[col]=np.nan
        d[col]=pd.to_numeric(d[col],errors='coerce').where(lambda x:x.between(0,48))
    groups={k:g for k,g in e.groupby('key')} if len(e) else {}
    rows=[]
    for _,r in d.iterrows():
        g=groups.get(r.key);vals=g.minutes.to_numpy(dtype=float) if g is not None else np.array([])
        count=len(vals);spread=float(np.ptp(vals)) if count else np.nan
        historical_pairs=[(r[c],w) for c,w in [('last5_mpg',3),('last10_mpg',2),('season_mpg',1)] if pd.notna(r[c])]
        history=float(np.average([v for v,w in historical_pairs],weights=[w for v,w in historical_pairs])) if historical_pairs else np.nan
        # Recent evidence gets weight; agreement is based on independent groups and absolute range.
        agree=count>=min_sources and spread<=4
        if agree:
            estimate=float(np.median(vals));method='independent_source_consensus';confidence='high' if (pd.notna(history) and abs(estimate-history)<=5) else 'medium'
        elif count and pd.notna(history):
            estimate=float(.65*np.median(vals)+.35*history);method='source_plus_history_disagreement' if spread>4 else 'source_plus_history';confidence='medium' if spread<=6 else 'low'
        elif count:
            estimate=float(np.median(vals));method='single_source_or_disagreement';confidence='low'
        elif pd.notna(history):
            estimate=history;method='historical_only';confidence='medium' if len(historical_pairs)>=2 else 'low'
        elif pd.notna(r.get('projected_minutes')):
            estimate=float(r.projected_minutes);method='DAILY_only_unverified';confidence='low'
        else:
            estimate=np.nan;method='no_defensible_estimate';confidence='missing'
        flag=str(r.get('injury_flag','')).upper()
        if flag=='O':estimate=0.;method='contest_out';confidence='excluded'
        rows.append(dict(independent_sources=count,source_spread=spread,historical_minutes=history,adjusted_minutes=estimate,minutes_method=method,confidence=confidence,source_names='; '.join(g.source.astype(str)) if g is not None else ''))
    result=pd.concat([d.reset_index(drop=True),pd.DataFrame(rows)],axis=1)
    result['fppm']=pd.to_numeric(result.projected_fd_points,errors='coerce')/pd.to_numeric(result.projected_minutes,errors='coerce').replace(0,np.nan)
    result['adjusted_fd_points']=result.fppm*result.adjusted_minutes
    result['eligible']=~result.injury_flag.fillna('').astype(str).str.upper().eq('O')
    result['projection_warning']=np.where(result.minutes_method.eq('DAILY_only_unverified'),'DAILY minutes not independently validated',np.where(result.confidence.eq('low'),'Uncertain minutes: scenario test required',''))
    return result

def allowed_slots(eligibility):
    # Preserve composite slots before splitting the slash-delimited export.
    tokens = set(re.sub(r'(?<![A-Za-z])F/C(?=/|$)', 'F',
                        re.sub(r'(?<![A-Za-z])G/F(?=/|$)', 'G', str(eligibility))).split('/'))
    slots = tokens - {'G', 'F'}
    if 'G' in tokens:
        slots.add('G/F')
    if 'F' in tokens:
        slots.add('F/C')
    return slots


def optimizer_pool_report(pool, *, exclude_uncertain=False):
    """Account for every original row using the same rules as the lineup solver."""
    score = pd.to_numeric(pool.adjusted_fd_points, errors='coerce')
    reason = pd.Series('selectable', index=pool.index)
    eligible = pool.eligible.eq(True).fillna(False)
    reason.loc[~eligible] = 'ineligible'
    reason.loc[eligible & ~np.isfinite(score)] = 'missing_or_invalid_projection'
    reason.loc[eligible & score.le(0)] = 'nonpositive_projection'
    if 'daily_salary_state' in pool:
        salary_hold = pool.daily_salary_state.eq('malformed') | (
            pool.daily_salary_state.eq('provided') & pool.daily_salary.ne(pool.salary))
        reason.loc[eligible & salary_hold] = 'daily_salary_review'
    if 'questionable_hold' in pool:
        reason.loc[eligible & pool.questionable_hold.eq(True)] = 'questionable_scenario_hold'
    if 'prelock_status' in pool:
        reason.loc[pool.prelock_status.eq('doubtful')] = 'official_doubtful_hold'
    usable = reason.eq('selectable')
    if exclude_uncertain:
        reason.loc[usable & pool.confidence.isin(['low','missing'])] = 'low_confidence_policy'
    usable = reason.eq('selectable')
    slots = set(roster_slots(pool))
    valid_slots = pool.roster_eligibility.map(lambda eligibility: bool(allowed_slots(eligibility) & slots))
    reason.loc[usable & ~valid_slots] = 'no_allowed_roster_slot'
    if 'ceiling_delivery_hold' in pool:
        reason.loc[reason.eq('selectable') & pool.ceiling_delivery_hold.eq(True)] = 'reviewed_fringe_ceiling_hold'
    columns = ('fanduel_id','fanduel_name','team','game','salary','roster_eligibility',
                              'eligible','injury_flag','prelock_status','import_issue','confidence',
                              'adjusted_fd_points','fallback_projection_applied','fallback_fd_points',
                              'fallback_method', 'contest_format', 'mvp_salary')
    return pool[[k for k in columns if k in pool]].assign(solver_decision=reason)


def optimize(pool, number=4, max_overlap=7, exclude_uncertain=False, blocked_pairs=(), *,
             exclude_rosters=(), objective_column="adjusted_fd_points", fixed_slots=None, closed_players=(),
             time_budget_seconds=None, required_players=(), excluded_players=(),
             minimum_premium_count=0, premium_salary=9000, portfolio_rosters=()):
    """Optimize the defensibly projected pool; optional pre-tip challenger constraints never change scores."""
    single_game = is_single_game(pool)
    slots = roster_slots(pool)
    roster_size = len(slots)
    closed_players = set(closed_players)
    if single_game and closed_players:
        raise ValueError('The entire NBA single-game contest locks at game start.')
    if single_game and (isinstance(max_overlap, (bool, np.bool_))
                        or not isinstance(max_overlap, (int, np.integer)) or max_overlap < 0):
        raise ValueError('Single-game overlap requires a nonnegative integer.')
    max_overlap = roster_overlap_cap(pool, max_overlap)
    if (isinstance(required_players, str) or isinstance(excluded_players, str)):
        raise ValueError('Challenger player constraints require collections of exact FanDuel IDs.')
    required, forbidden = set(required_players), set(excluded_players)
    if (isinstance(minimum_premium_count, (bool, np.bool_))
            or not isinstance(minimum_premium_count, (int, np.integer))
            or not 0 <= minimum_premium_count <= roster_size
            or isinstance(premium_salary, (bool, np.bool_))
            or not isinstance(premium_salary, (int, np.integer))
            or not 0 < premium_salary <= 60000):
        raise ValueError('Invalid challenger premium salary or count.')
    if required & forbidden or not (required | forbidden) <= set(pool.fanduel_id):
        raise ValueError('Challenger IDs must exist in the contest and cannot be both required and excluded.')
    if len(required) > roster_size:
        raise ValueError('Too many required challenger players.')
    peers = [set(roster) for roster in portfolio_rosters]
    if peers and (isinstance(max_overlap, (bool, np.bool_))
                  or not isinstance(max_overlap, (int, np.integer)) or not 0 <= max_overlap < roster_size
                  or any(len(peer) != roster_size or not peer <= set(pool.fanduel_id) for peer in peers)):
        raise ValueError('Portfolio overlap requires exact contest rosters and a valid cap.')
    if (required or forbidden or minimum_premium_count) and (fixed_slots or closed_players):
        raise ValueError('Challenger constraints are pre-tip only; use the existing late-swap path.')
    if time_budget_seconds is not None and (isinstance(time_budget_seconds, bool)
            or not np.isfinite(time_budget_seconds) or time_budget_seconds <= 0):
        raise ValueError('Optimization time budget must be finite and positive')
    deadline = None if time_budget_seconds is None else monotonic() + float(time_budget_seconds)
    teams = _single_game_teams(pool) if single_game else canonical_teams(pool)
    team_lookup = dict(zip(pool.fanduel_id, teams, strict=True)) if teams is not None else None
    eligibility_report = optimizer_pool_report(pool, exclude_uncertain=exclude_uncertain)
    a = pool.loc[eligibility_report.solver_decision.eq('selectable')].copy()
    if not required <= set(a.fanduel_id):
        raise ValueError('Required challenger players must pass ordinary solver eligibility.')
    if forbidden:
        a = a.loc[~a.fanduel_id.isin(forbidden)]
    fixed_slots = fixed_slots or {}
    pinned = pool.loc[pool.fanduel_id.isin(fixed_slots.values())]
    if len(pinned) != len(fixed_slots) or not pinned.fanduel_id.is_unique:
        raise ValueError('Locked players must exist exactly once in the contest pool.')
    if any(not isinstance(slot, int) or isinstance(slot, bool) or slot not in range(roster_size)
           for slot in fixed_slots):
        raise ValueError('Locked slots must be valid FanDuel slot indices.')
    if any(slots[slot] not in allowed_slots(row.roster_eligibility)
           for slot, row in ((slot, pinned.loc[pinned.fanduel_id.eq(pid)].iloc[0])
                             for slot, pid in fixed_slots.items())):
        raise ValueError('Locked player is not eligible for the assigned slot.')
    # A started player is immutable even if later ruled out. A newly pinned
    # player in an open game must still pass the ordinary eligibility checks.
    truly_closed = pinned.fanduel_id.isin(set(closed_players))
    invalid_open = pinned.loc[~truly_closed]
    held_ids = set(eligibility_report.loc[eligibility_report.solver_decision.isin(
        ['official_doubtful_hold', 'daily_salary_review', 'questionable_scenario_hold',
         'reviewed_fringe_ceiling_hold']), 'fanduel_id'])
    if (invalid_open.fanduel_id.isin(held_ids).any() or not invalid_open.eligible.all() or invalid_open.adjusted_fd_points.isna().any()
            or not np.isfinite(invalid_open.adjusted_fd_points).all()
            or (invalid_open.adjusted_fd_points <= 0).any()):
        raise ValueError('Open-game pinned players require eligible, finite positive projections.')
    # Started-game entries are immutable even when their projection is missing.
    # They contribute zero to the *optimization objective* (see c below);
    # preserve their original NaN in the output rather than fabricating points.
    a = a.loc[~a.fanduel_id.isin(set(closed_players) | set(fixed_slots.values()))]
    if not np.isfinite(a[objective_column]).all():
        raise ValueError('Objective requires finite scores for all optimizable players')
    if fixed_slots:
        a = pd.concat([a, pinned], ignore_index=True)
    if a.fanduel_id.isna().any() or a.fanduel_id.duplicated().any():
        raise ValueError('Optimizer requires unique FanDuel IDs')
    a=a.reset_index(drop=True)
    pinned_ids = set(fixed_slots.values())
    # Cache row metadata once; preserve pair order and exact MILP constraints.
    player_ids = a.fanduel_id.to_numpy()
    salaries = a.salary.to_numpy(dtype=float)
    scores = a[objective_column].to_numpy(dtype=float)
    eligibility = [allowed_slots(e) for e in a.roster_eligibility]
    # Unpinned UTIL seats are interchangeable and use a single capacity row.
    # Explicitly fixed slots retain separate constraints for each position.
    compact_util = not fixed_slots and not closed_players
    solve_slots = list(dict.fromkeys(slots)) if compact_util else slots
    slot_count = len(solve_slots)
    demand = np.ones(slot_count)
    if compact_util:
        demand[-1] = slots.count('UTIL')
    pairs = [(i,j) for i,pid in enumerate(player_ids) for j,slot in enumerate(solve_slots)
             if slot in eligibility[i]
             and (fixed_slots[j] == pid if j in fixed_slots else pid not in pinned_ids)]
    n=len(pairs)
    if not n:raise ValueError('No projected eligible players')
    player_index, slot_index = np.asarray(pairs, dtype=int).T
    columns = np.arange(n)
    A=lil_matrix((slot_count+len(a)+1,n))
    A[slot_index,columns]=1
    A[slot_count+player_index,columns]=1
    role_salaries = salaries[player_index]
    role_scores = scores[player_index]
    if single_game:
        if 'mvp_salary' not in a:
            raise ValueError('Single-game NBA requires original contest MVP salaries.')
        mvp_indices = np.array(solve_slots)[slot_index] == 'MVP'
        mvp_salaries = pd.to_numeric(a.mvp_salary, errors='coerce').to_numpy(dtype=float)
        role_salaries = np.where(mvp_indices, mvp_salaries[player_index], role_salaries)
        if (not np.isfinite(role_salaries).all() or (role_salaries <= 0).any()
                or (role_salaries % 1 != 0).any() or (role_salaries > 60000).any()):
            raise ValueError('An eligible single-game role is missing its valid original contest salary.')
        role_scores = role_scores * np.where(mvp_indices, point_multiplier('MVP'), 1.)
    A[-1,columns]=role_salaries
    c=np.where(np.isin(slot_index,list(fixed_slots)),0.,-role_scores)
    normalized_names = [norm(name) for name in a.fanduel_name]
    blocked_indices=[]
    for x,y in blocked_pairs:
        names={norm(x),norm(y)}
        inds={i for i,name in enumerate(normalized_names) if name in names}
        if len(inds)==2:blocked_indices.append(inds)
    low=np.r_[demand,np.zeros(len(a)),0];high=np.r_[demand,np.ones(len(a)),60000]
    # The roster size and each format's per-team cap enforce its minimum team count.
    if team_lookup is not None:
        codes = np.array([team_lookup[p] for p in player_ids])
        team_rows = np.array([(codes[player_index] == team).astype(int) for team in sorted(set(codes))])
        A = vstack([A.tocsr(), lil_matrix(team_rows).tocsr()]).tolil()
        low = np.r_[low, np.zeros(len(team_rows))]
        high = np.r_[high, np.full(len(team_rows), SINGLE_GAME_MAX_PER_TEAM if single_game else MAX_PER_TEAM)]
    challenger_rows = []
    challenger_low = []
    challenger_high = []
    for pid in sorted(required):
        challenger_rows.append((player_ids[player_index] == pid).astype(int))
        challenger_low.append(1)
        challenger_high.append(1)
    if minimum_premium_count:
        challenger_rows.append((salaries[player_index] >= premium_salary).astype(int))
        challenger_low.append(minimum_premium_count)
        challenger_high.append(roster_size)
    if challenger_rows:
        A = vstack([A.tocsr(), lil_matrix(np.array(challenger_rows)).tocsr()]).tolil()
        low = np.r_[low, challenger_low]
        high = np.r_[high, challenger_high]
    excluded = [set(roster) for roster in exclude_rosters]
    sets=[];out=[]
    audit_fallback = 'fallback_projection_applied' in a and a.fallback_projection_applied.eq(True).any()
    for t in range(number):
        if deadline is not None and monotonic() >= deadline:
            break
        mat=A.tocsr();lo=low.copy();hi=high.copy();extra=[];elow=[];ehigh=[]
        for s in sets:
            extra.append(np.isin(player_index,list(s)).astype(int));elow.append(0);ehigh.append(max_overlap)
        for peer in peers:
            extra.append(np.isin(player_ids[player_index], list(peer)).astype(int))
            elow.append(0)
            ehigh.append(max_overlap)
        for roster in excluded:
            extra.append(np.isin(player_ids[player_index],list(roster)).astype(int))
            elow.append(0)
            ehigh.append(roster_size - 1)
        for inds in blocked_indices:
            extra.append(np.isin(player_index,list(inds)).astype(int));elow.append(0);ehigh.append(1)
        if extra:
            mat=vstack([mat,lil_matrix(np.array(extra)).tocsr()]);lo=np.r_[lo,elow];hi=np.r_[hi,ehigh]
        limit = 35 if deadline is None else min(35, deadline - monotonic())
        if limit <= 0:
            break
        sol=milp(c,integrality=np.ones(n),bounds=Bounds(np.zeros(n),np.ones(n)),constraints=LinearConstraint(mat,lo,hi),options={'time_limit':limit})
        if sol.x is None:break
        assignments = [(i, j) for k, (i, j) in enumerate(pairs) if sol.x[k] > .5]
        if fixed_slots or closed_players or single_game:
            assignments.sort(key=lambda pair: pair[1])
        selected = [(solve_slots[j], a.iloc[i]) for i, j in assignments]
        ids={i for k,(i,j) in enumerate(pairs) if sol.x[k]>.5};sets.append(ids)
        assert len(selected) == roster_size and len({r.fanduel_id for _, r in selected}) == roster_size
        assert Counter(slot for slot, _ in selected) == Counter(slots)
        assert sum(int(slot_salary(r, slot)) for slot, r in selected) <= 60000
        if any(len(peer & {r.fanduel_id for _, r in selected}) > max_overlap for peer in peers):
            raise ValueError('Solver returned a roster violating submitted-portfolio overlap.')
        if (not required <= {r.fanduel_id for _, r in selected}
                or forbidden & {r.fanduel_id for _, r in selected}
                or sum(r.salary >= premium_salary for _, r in selected) < minimum_premium_count):
            raise ValueError('Solver returned a roster violating challenger constraints.')
        if single_game:
            if len({team_lookup[r.fanduel_id] for _, r in selected}) != 2:
                raise ValueError('Solver returned invalid single-game team composition')
        elif team_lookup is not None and not legal_team_counts(team_lookup[r.fanduel_id] for _,r in selected):
            raise ValueError('Solver returned invalid team composition')
        for slot, row in selected:
            minutes = round(float(row.adjusted_minutes), 2) if pd.notna(row.adjusted_minutes) else float('nan')
            selected_row = {'lineup': t + 1, 'slot': slot, 'player': row.fanduel_name,
                            'salary': int(slot_salary(row, slot)), 'adjusted_minutes': minutes,
                            'adjusted_fd_points': round(float(row.adjusted_fd_points) * point_multiplier(slot), 2),
                            'confidence': row.confidence, 'method': row.minutes_method, 'injury_flag': row.injury_flag,
                            'fanduel_id': row.fanduel_id, 'solver_optimal': sol.status == 0,
                            'team_rules_verified': team_lookup is not None}
            if single_game:
                selected_row['score_multiplier'] = point_multiplier(slot)
            if audit_fallback:
                selected_row['fallback_projection_applied'] = row.fallback_projection_applied
                selected_row['fallback_method'] = row.get('fallback_method', '')
            out.append(selected_row)
    return pd.DataFrame(out)


def reconcile_entered_lineup(pool, lineup):
    """Reconcile an entered roster or exported swap against the authoritative pool."""
    slots, labels = roster_slots(pool), slot_labels(pool)
    single_game = is_single_game(pool)
    slot_error = ('Provide one lineup with the MVP and five UTIL slots in entry order.' if single_game else
                  'Provide one lineup with all nine FanDuel slots in entry order.')
    if not {'slot', 'fanduel_id'} <= set(lineup):
        raise ValueError(slot_error)
    if Counter(lineup.slot) == Counter(labels):
        order = labels
    elif Counter(lineup.slot) == Counter(slots):
        order = slots
    else:
        raise ValueError(slot_error)
    if not lineup.fanduel_id.is_unique or not lineup.fanduel_id.isin(pool.fanduel_id).all():
        size = 'six' if single_game else 'nine'
        raise ValueError(f'The lineup must have {size} unique players from this contest.')
    columns = ['fanduel_id', 'fanduel_name', 'salary', 'roster_eligibility', 'adjusted_fd_points']
    if single_game:
        if 'mvp_salary' not in pool:
            raise ValueError('Single-game NBA requires original contest MVP salaries.')
        columns.append('mvp_salary')
    entries = lineup[['slot', 'fanduel_id']].merge(
        pool[columns],
        on='fanduel_id', validate='one_to_one',
    )
    # Stable ordering preserves unnumbered UTIL rows from original uploads.
    entries = entries.sort_values('slot', key=lambda slots: slots.map(list(order).index),
                                  kind='stable', ignore_index=True).assign(slot=slots)
    if single_game:
        mvp = entries.slot.eq('MVP')
        entries['salary'] = entries.salary.where(~mvp, entries.mvp_salary)
        entries['adjusted_fd_points'] = pd.to_numeric(entries.adjusted_fd_points, errors='coerce').mul(
            entries.slot.map(point_multiplier))
        entries = entries.drop(columns='mvp_salary')
    salaries = pd.to_numeric(entries.salary, errors='coerce')
    if (not np.isfinite(salaries).all() or salaries.le(0).any() or salaries.mod(1).ne(0).any()
            or salaries.sum() > 60000
            or any(row.slot not in allowed_slots(row.roster_eligibility) for row in entries.itertuples())):
        raise ValueError('The entered lineup exceeds the salary cap or has an invalid slot.')
    validate_roster_teams(pool, lineup.fanduel_id)
    return entries.assign(salary=salaries.astype(int))


def optimize_late_swap(pool, lineup, closed_players, *, exclude_uncertain=False, time_budget_seconds=None,
                       objective_column='adjusted_fd_points', peer_rosters=(), max_overlap=7):
    """Rebuild one entered lineup with started players fixed in their original slots."""
    if is_single_game(pool):
        raise ValueError('The entire NBA single-game contest locks at game start.')
    if objective_column not in ('adjusted_fd_points', 'gpp_objective') or objective_column not in pool:
        raise ValueError('Late swap requires the active reviewed projection objective.')
    entries = reconcile_entered_lineup(pool, lineup)
    peers = [reconcile_entered_lineup(pool, roster).fanduel_id.tolist() for roster in peer_rosters]
    closed_players = set(closed_players)
    if not closed_players:
        raise ValueError('Late swap requires at least one closed contest game.')
    fixed = entries.loc[entries.fanduel_id.isin(closed_players), 'fanduel_id'].to_dict()
    replacement = optimize(pool, number=1, fixed_slots=fixed, closed_players=closed_players,
                           exclude_uncertain=exclude_uncertain, time_budget_seconds=time_budget_seconds,
                           objective_column=objective_column, max_overlap=max_overlap, portfolio_rosters=peers)
    if replacement.empty:
        raise ValueError('No legal late-swap lineup fits the locked slots and remaining projected pool.')
    from nba_swap_execution import find_executable_layout, LABELS
    before = entries.fanduel_id.tolist()
    target = replacement.fanduel_id.tolist()
    roster, steps = find_executable_layout(pool, before, target, closed_players)
    if roster is None:
        roster = target
    replacement = replacement.set_index('fanduel_id').loc[list(roster)].reset_index()
    replacement['slot'] = SLOTS
    sequence = {step['slot']: i+1 for i, step in enumerate(steps or ())}
    replacement['execution_order'] = [sequence.get(label, 0) for label in LABELS]
    replacement['execution_mode'] = ('multi_slot_unverified' if steps is None
                                      else 'direct' if steps else 'no_change')
    team_lookup = pool.set_index('fanduel_id')['team'] if 'team' in pool else {}
    replacement['team'] = [team_lookup.get(pid, '') for pid in roster]
    replacement['entered_team'] = [team_lookup.get(pid, '') for pid in before]
    locked = replacement.fanduel_id.isin(fixed.values())
    changed = replacement.fanduel_id.ne(entries.fanduel_id)
    original_points = entries.adjusted_fd_points.round(2)
    points_delta = (replacement.adjusted_fd_points - original_points).round(2)
    result = replacement.assign(
        locked=locked, changed=changed, entered_player=entries.fanduel_name,
        entered_fanduel_id=entries.fanduel_id, entered_salary=entries.salary, entered_fd_points=original_points,
        fd_points_delta=points_delta.where(changed, 0),
    )
    if objective_column != 'adjusted_fd_points' or peers:
        scores = pool.set_index('fanduel_id')[objective_column]
        result['objective_column'] = objective_column
        result['objective_value'] = result.fanduel_id.map(scores)
        result['entered_objective_value'] = entries.fanduel_id.map(scores)
        result['objective_delta'] = (result.objective_value - result.entered_objective_value).where(changed, 0)
        if peers:
            result['max_peer_overlap'] = max(len(set(roster).intersection(peer)) for peer in peers)
            result['peer_overlap_cap'] = max_overlap
    return result
