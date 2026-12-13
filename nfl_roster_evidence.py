"""Advisory game-day roster reconciliation; never changes a frozen projection."""
from datetime import datetime, timedelta
from collections import defaultdict
import csv
from io import StringIO
from urllib.parse import urlsplit

ROSTER_SELECTABLE = {'confirmed_active', 'verified_team_unit'}
ROSTER_RESOLVED = ROSTER_SELECTABLE | {'confirmed_inactive', 'contest_out_unverified'}
PENDING_DAY_STATUS = 'unresolved_requires_game_day_evidence'
OFFICIAL_REVIEW_FIELDS = ('player_id', 'team', 'game', 'status', 'source', 'record_id', 'published_at',
                          'observed_at', 'reviewer', 'explicit_status_evidence')


def provisional_player(player, decision):
    """Allow a numerical candidate to remain provisional while its status is pending."""
    return (decision == PENDING_DAY_STATUS and not player.get('injury_flag')
            and player.get('status') in ('', 'unknown', None))


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError('Timezone-aware timestamp required')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('Timezone-aware timestamp required')
    return stamp


def read_official_roster_review(raw, players, *, cutoff_utc):
    """Read direct official activity verified by an operator on the exact contest pool."""
    source = csv.DictReader(StringIO(raw.decode('utf-8-sig')))
    if tuple(source.fieldnames or ()) != OFFICIAL_REVIEW_FIELDS:
        raise ValueError('Use the exported NFL official roster review CSV header.')
    evidence, records = [], set()
    for row in source:
        if row.get('status') == '' and None not in row:
            continue
        url = urlsplit(row.get('source') or '')
        host = url.hostname or ''
        clubs = {club.strip() for club in (row.get('game') or '').split('@')}
        official_host = (host == 'nfl.com' or host.endswith('.nfl.com')
                         or host in {'patriots.com', 'www.patriots.com'} and 'NE' in clubs)
        identity = row.get('player_id'), row.get('record_id')
        if (None in row or identity in records or url.scheme != 'https' or not official_host
                or url.username or url.password or url.fragment
                or any(not (row.get(k) or '').strip() for k in ('reviewer', 'explicit_status_evidence'))):
            raise ValueError('Each NFL roster decision requires a unique official HTTPS record and explicit status review.')
        records.add(identity)
        evidence.append(dict(row, official=True))
    reviewed = reconcile_roster(players, evidence, cutoff_utc=cutoff_utc)
    if reviewed['rejected']:
        raise ValueError('Official roster decisions conflict with contest identity or time: ' + ', '.join(
            f"{row['player_id']} ({row['reason']})" for row in reviewed['rejected']))
    return evidence


def reconcile_roster(players, evidence, *, cutoff_utc):
    """Only explicit, exact-identity official game-day status can supersede stale roster labels.

    Players: player_id, team, game, contest_status, roster_status and optional
    positions. Evidence:
    player_id, team, game, status (active/inactive), official, source, record_id,
    published_at, observed_at. Caller must attest the source and game scope.
    A publication must fall within 24 hours before cutoff. Missing status, practice
    squad elevation, or late outcomes cannot certify activity.
    A contest OUT conflict requires review; never silently unlock an entry.
    An unflagged DST can use a positive official report for an individual on
    its exact team and game. Record team-unit verification separately.
    """
    cutoff = _stamp(cutoff_utc)
    earliest = cutoff - timedelta(hours=24)
    pool = {p['player_id']: p for p in players}
    if len(pool) != len(players) or not pool:
        raise ValueError('Unique contest IDs required')
    accepted = defaultdict(list)
    rejected = []
    for e in evidence:
        pid = e.get('player_id')
        p = pool.get(pid)
        reason = None
        if p is None or (e.get('team'), e.get('game')) != (p['team'], p['game']):
            reason = 'identity_mismatch'
        elif (e.get('official') is not True or e.get('status') not in {'active', 'inactive'}
              or not all(isinstance(e.get(k), str) and e[k].strip() for k in ('source', 'record_id'))):
            reason = 'not_explicit_official_status'
        else:
            try:
                published, observed = _stamp(e.get('published_at')), _stamp(e.get('observed_at'))
                if not published <= observed <= cutoff:
                    reason = 'post_cutoff_or_invalid_chronology'
                elif published < earliest:
                    reason = 'stale_game_day_status'
            except (TypeError, ValueError):
                reason = 'invalid_timestamp'
        if reason:
            rejected.append({'player_id': pid, 'record_id': e.get('record_id'), 'reason': reason})
        else:
            accepted[pid].append((published, e))
    rows = []
    for pid, p in pool.items():
        records = accepted[pid]
        latest = [e for t, e in records if t == max(x[0] for x in records)] if records else []
        states = {e['status'] for e in latest}
        contest_out = str(p.get('contest_status', '')).strip().lower() in {'o','out','inactive','ir','suspended'}
        if len(states) > 1:
            decision = 'conflicting_official_status_review'
        elif states == {'inactive'}:
            decision = 'confirmed_inactive'
        elif states == {'active'}:
            decision = 'contest_out_conflict_review' if contest_out else 'confirmed_active'
        elif contest_out:
            decision = 'contest_out_unverified'
        else:
            decision = PENDING_DAY_STATUS
        rows.append({'player_id': pid, 'roster_status': p.get('roster_status'), 'decision': decision,
                     'latest_record_ids': sorted({e['record_id'] for e in latest})})
    active_by_team = defaultdict(set)
    for row in rows:
        p = pool[row['player_id']]
        if row['decision'] == 'confirmed_active' and p.get('positions') != ['DEF']:
            active_by_team[p['team'], p['game']].update(row['latest_record_ids'])
    for row in rows:
        p = pool[row['player_id']]
        team_records = active_by_team.get((p['team'], p['game']))
        if (p.get('positions') == ['DEF'] and row['decision'] == PENDING_DAY_STATUS
                and p.get('contest_status') in ('', 'unknown', None) and team_records):
            row['decision'] = 'verified_team_unit'
            row['team_confirmation_record_ids'] = sorted(team_records)
    return {'rows': rows, 'rejected': rejected, 'advisory_only': True}
