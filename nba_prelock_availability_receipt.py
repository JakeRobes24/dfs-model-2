"""Timed confirmed-starter coverage for the exact NBA contest pool."""
import json
from collections import defaultdict
from datetime import datetime, timedelta

from prelock import OFFICIAL_OUT
from slate_import import matchup_key, team_code
from slate_research import ET, RW_LINEUPS, match_public


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else None


def audit_starters(scored, notes, schedule, *, slate, checked_at, freshness_minutes):
    """Require a fresh, complete provider-confirmed five and exact contest IDs.

    This reports observed starter coverage. It does not establish other players'
    availability, league-origin confirmation, or the operator's actual lock.
    """
    teams = {(matchup_key(row.game), row.team) for row in scored.itertuples()}
    times = defaultdict(list)
    for game in schedule:
        codes = [team_code((game.get(side) or {}).get('teamTricode', ''))
                 for side in ('awayTeam', 'homeTeam')]
        times[matchup_key('@'.join(codes))].append(game)

    source = defaultdict(list)
    matched = match_public(scored, (note for note in notes if note.get('source') == RW_LINEUPS
                                    and note.get('official') is True and note.get('starter') == 'starter'), slate=slate)
    for note in matched:
        source[matchup_key(note['game']), note['team']].append(note)

    statuses = scored.set_index('fanduel_id').prelock_status.to_dict()
    reports = []
    for game, team in sorted(teams):
        records = times[game]
        scheduled = records[0] if len(records) == 1 else {}
        tip = _timestamp(scheduled.get('gameTimeUtc'))
        actual_start = _timestamp(scheduled.get('actualStartTimeUTC'))
        verified_tip = tip is not None and tip.astimezone(ET).date() == slate
        live = scheduled.get('gameStatus') in (2, 3) or (actual_start is not None and actual_start <= checked_at)
        captured = defaultdict(list)
        for row in source[game, team]:
            observed = _timestamp(row.get('observed_at'))
            retrieved = _timestamp(row.get('retrieved_at'))
            if (verified_tip and not live and observed is not None and retrieved is not None
                    and checked_at - timedelta(minutes=freshness_minutes) <= observed <= retrieved <= checked_at < tip):
                captured[retrieved].append((row['fanduel_id'], observed))
        newest = max(captured, default=None)
        current = captured[newest] if newest is not None else []
        matched_ids = sorted(pid for pid, _ in current)
        oldest_observed = min((observed for _, observed in current), default=None)
        reasons = []
        if not verified_tip:
            reasons.append('schedule_missing_or_ambiguous')
        elif live or checked_at >= tip:
            reasons.append('scheduled_or_reported_start_reached')
        elif newest is None:
            reasons.append('no_fresh_pretip_provider_capture')
        elif len(matched_ids) != 5 or len(set(matched_ids)) != 5:
            reasons.append('incomplete_or_ambiguous_starter_identities')
        conflicts = sorted(pid for pid in set(matched_ids) if statuses[pid] in OFFICIAL_OUT)
        if conflicts:
            reasons.append('starter_conflicts_with_reviewed_out_status')
        reports.append(dict(game=game, team=team, tip=tip.isoformat() if verified_tip else None,
                            observed_at=oldest_observed.isoformat() if oldest_observed else None,
                            retrieved_at=newest.isoformat() if newest else None,
                            starter_ids=matched_ids, conflicting_ids=conflicts, reasons=reasons))
    return dict(source=RW_LINEUPS, source_type='provider_reported_confirmed',
                freshness_minutes=freshness_minutes, checked_at=checked_at.isoformat(), teams=reports,
                confirmed_teams=sum(not row['reasons'] for row in reports),
                final_entry_certified=False)


STARTER_ARCHIVE = 'nba_last_pretip_starters.json'


def preserve_pretip_starters(current, previous=None):
    """Retain each team's last complete pre-tip observation in the same slate.

    Current coverage stays separate. A later incomplete, disputed or locked
    check never rewrites the earlier matched five as current availability.
    """
    saved = json.loads(previous)['teams'] if previous else []
    scope = {(row['game'], row['team']) for row in current['teams']}
    retained = {(row['game'], row['team']): row for row in saved if (row['game'], row['team']) in scope}
    for row in current['teams']:
        if row['reasons']:
            continue
        key = row['game'], row['team']
        before = retained.get(key)
        if before is None or _timestamp(row['retrieved_at']) > _timestamp(before['retrieved_at']):
            retained[key] = dict(row, checked_at=current['checked_at'])
    return dict(source=current['source'], final_entry_certified=False,
                teams=[retained[key] for key in sorted(retained)])
