"""Conservative player identity checks for snapshots and exact NBA contest joins."""
from collections import defaultdict
import re
import pandas as pd

from slate_import import contest_player_keys, game_code, matchup_key, player_key, team_code

# Stable FanDuel player suffix, confirmed NFL roster position and display variants.
# Each join still binds the current original contest team and game independently.
NFL_NAME_VARIANTS = {
    '91626': ('RB', 'James Cook III', 'James Cook'),
    '89956': ('RB', 'Travis Etienne Jr.', 'Travis Etienne'),
    '40442': ('RB', 'Aaron Jones Sr.', 'Aaron Jones'),
    '55635': ('WR', 'Chris Godwin Jr.', 'Chris Godwin'),
    '86080': ('TE', 'Kyle Pitts Sr.', 'Kyle Pitts'),
    '88297': ('TE', 'Chig Okonkwo', 'Chigoziem Okonkwo'),
    '120093': ('WR', 'Marvin Mims Jr.', 'Marvin Mims'),
    '128912': ('WR', 'Mitch Tinsley', 'Mitchell Tinsley'),
    '70661': ('WR', 'Velus Jones Jr.', 'Velus Jones'),
    '129315': ('QB', 'Anthony Richardson Sr.', 'Anthony Richardson'),
    '91583': ('QB', 'Stetson Bennett IV', 'Stetson Bennett'),
}


def nfl_contest_name_keys(row):
    from nfl_daily_audit import TEAMS, norm, team

    name = norm(row['player'])
    if row.get('positions') == ['DEF']:
        full_name = TEAMS.get(team(row.get('team')))
        if full_name and name == norm(full_name):
            # Original provider boards may abbreviate a team defense to its mascot.
            return {name, norm(full_name.rsplit(' ', 1)[-1])}
    player_id = row.get('player_id') or row.get('fanduel_id') or ''
    variant = NFL_NAME_VARIANTS.get(player_id.rsplit('-', 1)[-1])
    if variant and row.get('positions') == [variant[0]]:
        keys = {norm(value) for value in variant[1:]}
        if name in keys:
            return keys
    return {name}


def nba_roster_key(name_key, team, game):
    """Canonical name key, club and matchup from one dated roster."""
    club = team_code(team)
    matchup = matchup_key(game_code(game))
    return (matchup, club, name_key) if name_key and club and club in matchup.split('/') else None


def contest_identity_review(sport, pool, observations, *, slate, cutoff):
    """Reconcile dated provider IDs to one exact contest without inferring activity.

    Observations are typed intake rows from a source adapter or a reviewed raw
    capture. This checks join, scope, provenance fields and clock consistency.
    Source acquisition and numerical eligibility remain the caller's checks.
    """
    from evidence import publication_times
    from nfl_daily_audit import game as nfl_game, norm as nfl_name, team as nfl_team

    if sport not in {'NBA', 'NFL'}:
        raise ValueError('Use NBA or NFL identity review.')
    cutoff = pd.Timestamp(cutoff)
    if cutoff.tzinfo is None:
        raise ValueError('Identity review requires a timezone-aware cutoff.')

    def identity(name, team, game):
        if sport == 'NBA':
            return nba_roster_key(name, team, game)
        club, matchup = nfl_team(team), nfl_game(game)
        return (matchup, club, name) if name and matchup and club in matchup.split('@') else None

    # FanDuel's original row identifies salary, eligibility and scheduled game.
    # Existing verified NBA aliases are scoped through that exact row.
    by_key = defaultdict(set)
    contest_ids = set()
    for row in pool:
        pid = row['fanduel_id']
        if not isinstance(pid, str) or not re.fullmatch(r'\d+-\d+', pid) or pid in contest_ids:
            raise ValueError('Use one authoritative pool with distinct contest identities.')
        contest_ids.add(pid)
        keys = (contest_player_keys(row['player'], pid, team=row['team'], game=row['game']) if sport == 'NBA'
                else nfl_contest_name_keys(row))
        for name in keys:
            key = identity(name, row['team'], row['game'])
            if key is None:
                raise ValueError('Contest identity lacks an exact name, team or game.')
            by_key[key].add(pid)
    if len({pid.split('-', 1)[0] for pid in contest_ids}) != 1:
        raise ValueError('Use one exact contest for identity review.')
    candidates = []
    provider_assignments = defaultdict(set)
    contest_assignments = defaultdict(set)
    for row in observations:
        out = {**row, 'matched_contest_id': None}
        observed = publication_times(pd.Series([row.get('retrieved_at')])).iloc[0]
        family, provider_id = row.get('source_family'), row.get('provider_player_id')
        normalized = (player_key if sport == 'NBA' else nfl_name)(row.get('player') or '')
        key = identity(normalized, row.get('team') or '', row.get('game') or '')
        matches = by_key.get(key, set())
        if row.get('slate_date') != slate.isoformat():
            reason = 'wrong_slate'
        elif (not isinstance(family, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', family)
              or not isinstance(provider_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', provider_id)
              or not isinstance(row.get('source'), str) or not row['source'].strip()
              or not re.fullmatch(r'[a-f0-9]{64}', str(row.get('raw_sha256', '')))):
            reason = 'missing_source_identity_or_provenance'
        elif pd.isna(observed) or observed > cutoff:
            reason = 'invalid_or_future_retrieval'
        elif len(matches) != 1:
            reason = 'ambiguous_contest_identity' if matches else 'unmatched_name_team_game'
        else:
            pid = next(iter(matches))
            if row.get('fanduel_id') not in (None, pid):
                reason = 'conflicting_contest_id'
            else:
                reason = 'matched_exact_identity'
                out['matched_contest_id'] = pid
                provider_assignments[family, provider_id].add(pid)
                contest_assignments[family, pid].add(provider_id)
        candidates.append(dict(out, identity_review=reason))
    for out in candidates:
        pid = out['matched_contest_id']
        if pid is not None:
            family, provider_id = out['source_family'], out['provider_player_id']
            if len(provider_assignments[family, provider_id]) != 1 or len(contest_assignments[family, pid]) != 1:
                out.update(matched_contest_id=None, identity_review='conflicting_provider_id')
    return candidates


def audit(left, right):
    for df in (left,right):
        if not {'fanduel_id','name'} <= set(df.columns):
            raise ValueError('Required columns: fanduel_id, name')
        if df.fanduel_id.isna().any() or df.name.isna().any() or df.fanduel_id.duplicated().any():
            raise ValueError('Missing or duplicate IDs/names')
    def prepare(df):
        x=df[['fanduel_id','name']].copy()
        x['suffix']=x.fanduel_id.astype(str).str.extract(r'^\d+-(\d+)$')[0]
        if x.suffix.isna().any(): raise ValueError('Unexpected ID format')
        if x.suffix.duplicated().any(): raise ValueError('Duplicate suffix within slate')
        x['normalized_name']=x.name.astype(str).str.strip().str.casefold()
        return x
    a,b=prepare(left),prepare(right)
    joined=a.merge(b,on='suffix',how='inner',suffixes=('_left','_right'),validate='one_to_one')
    joined['name_agrees']=joined.normalized_name_left.eq(joined.normalized_name_right)
    joined['review_status']=joined.name_agrees.map({True:'candidate_same_player_not_verified',False:'conflicting_name_do_not_merge'})
    return joined
