"""Timed confirmed-starter coverage for the exact NBA contest pool."""
import json
from collections import defaultdict
from datetime import datetime, timedelta

from nba_live_starters import league_starter
from prelock import OFFICIAL_OUT
from slate_import import game_code, matchup_key, team_code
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

    Compare complete lineups per origin, retain disputes, and keep coverage
    separate from other players' availability and the operator's actual lock.
    """
    teams = {(matchup_key(row.game), row.team) for row in scored.itertuples()}
    times = defaultdict(list)
    for game in schedule:
        codes = [team_code((game.get(side) or {}).get('teamTricode', ''))
                 for side in ('awayTeam', 'homeTeam')]
        times[matchup_key('@'.join(codes))].append(game)

    source = defaultdict(list)
    raw = [note for note in notes if note.get('official') is True and note.get('starter') == 'starter'
           and (note.get('source') == RW_LINEUPS or league_starter(note))
           and (note.get('slate_date') is None or str(note['slate_date']) == slate.isoformat())]
    matched = match_public(scored, (dict(note, capture_row=index) for index, note in enumerate(raw)), slate=slate)
    ids = {note['capture_row']: note['fanduel_id'] for note in matched}
    for index, note in enumerate(raw):
        source[matchup_key(game_code(note.get('game'))), team_code(note.get('team'))].append((note, ids.get(index)))

    statuses = dict(zip(scored.fanduel_id, scored.get('prelock_status', [''] * len(scored))))
    reports = []
    for game, team in sorted(teams):
        records = times[game]
        scheduled = records[0] if len(records) == 1 else {}
        tip = _timestamp(scheduled.get('gameTimeUtc'))
        actual_start = _timestamp(scheduled.get('actualStartTimeUTC'))
        verified_tip = tip is not None and tip.astimezone(ET).date() == slate
        live = str(scheduled.get('gameStatus')) in ('2', '3') or (actual_start is not None and actual_start <= checked_at)
        captured = defaultdict(list)
        for row, player_id in source[game, team]:
            observed = _timestamp(row.get('observed_at'))
            retrieved = _timestamp(row.get('retrieved_at'))
            origin = 'provider_reported_confirmed' if row['source'] == RW_LINEUPS else 'nba_live_box'
            exact = origin == 'provider_reported_confirmed' or row.get('game_id') == str(scheduled.get('gameId'))
            if (exact and verified_tip and not live and observed is not None and retrieved is not None
                    and checked_at - timedelta(minutes=freshness_minutes) <= observed <= retrieved <= checked_at < tip):
                captured[origin, retrieved].append((row, player_id, observed))
        origins = {}
        for (origin, retrieved), capture in sorted(captured.items()):
            players = sorted(player_id for _, player_id, _ in capture if player_id is not None)
            hashes = {row.get('capture_sha256') for row, _, _ in capture}
            origins[origin] = dict(source=capture[0][0]['source'], source_type=origin, starter_ids=players,
                                   observed_at=min(observed for _, _, observed in capture).isoformat(),
                                   retrieved_at=retrieved.isoformat(),
                                   capture_sha256=next(iter(hashes)) if len(hashes) == 1 else None,
                                   complete=len(capture) == 5 and len(set(players)) == 5 and len(hashes) == 1)
        valid = {origin: capture for origin, capture in origins.items() if capture['complete']}
        current = (valid.get('nba_live_box') or valid.get('provider_reported_confirmed')
                   or max(origins.values(), key=lambda row: row['retrieved_at'], default={}))
        matched_ids = current.get('starter_ids', [])
        reasons = []
        if not verified_tip:
            reasons.append('schedule_missing_or_ambiguous')
        elif live or checked_at >= tip:
            reasons.append('scheduled_or_reported_start_reached')
        elif not origins:
            reasons.append('no_fresh_pretip_provider_capture')
        elif not valid:
            reasons.append('incomplete_or_ambiguous_starter_identities')
        elif len({tuple(capture['starter_ids']) for capture in valid.values()}) > 1:
            reasons.append('confirmed_starter_sources_disagree')
        conflicts = sorted(pid for pid in set(matched_ids) if statuses[pid] in OFFICIAL_OUT)
        if conflicts:
            reasons.append('starter_conflicts_with_reviewed_out_status')
        reports.append(dict(game=game, team=team, tip=tip.isoformat() if verified_tip else None,
                            observed_at=current.get('observed_at'), retrieved_at=current.get('retrieved_at'),
                            source=current.get('source'), source_type=current.get('source_type'),
                            capture_sha256=current.get('capture_sha256'), provider_captures=list(origins.values()),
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
