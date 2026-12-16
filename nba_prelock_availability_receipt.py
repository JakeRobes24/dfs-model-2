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


def recover_injury_report(raw, authenticated_notes, slate, cutoff):
    """Recover omitted rows from a PDF already attested by the original packet."""
    from hashlib import sha256
    from slate_research import injury_records, injury_report_timestamp

    digest = sha256(raw).hexdigest()
    observations = {(row.get('source'), row.get('published_at'), row.get('retrieved_at'))
                    for row in authenticated_notes if row.get('official') is True and row.get('raw_sha256') == digest}
    if len(observations) != 1:
        raise ValueError('Original injury report is not uniquely attested by this packet.')
    source, published, retrieved = next(iter(observations))
    publication, retrieval = _timestamp(published), _timestamp(retrieved)
    if not (publication is not None and retrieval is not None and publication <= retrieval <= cutoff
            and injury_report_timestamp(source or '', slate, cutoff) == publication):
        raise ValueError('Attested injury report lacks exact publication and retrieval before cutoff.')
    return [dict(row, published_at=published, retrieved_at=retrieved, raw_sha256=digest,
                 slate_date=slate.isoformat())
            for row in injury_records(raw, slate, publication, source)]


def availability_bulletin(pool, notes, schedule, *, slate, cutoff, started, starter_freshness,
                          expected_starters=(), entered=()):
    """Report explicit professional availability, roster flags and starter evidence for the whole slate."""
    from slate_research import INJURY_HOST, player_key
    from provider_identity import provider_family

    games = {matchup_key(game) for game in pool.game}
    allowed = OFFICIAL_OUT | {'available', 'probable', 'questionable', 'doubtful', 'gtd'}
    relevant = []
    seen = set()
    for row in notes:
        source, value = row.get('source'), (row.get('status') or '').strip().lower()
        published = _timestamp(row.get('published_at') or row.get('observed_at'))
        retrieved = _timestamp(row.get('retrieved_at') or row.get('observed_at'))
        game = matchup_key(game_code(row.get('game')))
        if not (isinstance(source, str) and source and value in allowed and game
                and published is not None and retrieved is not None and published <= retrieved <= cutoff
                and (row.get('slate_date') or slate.isoformat()) == slate.isoformat()):
            continue
        key = (player_key(row.get('player', '')), row.get('team'), game, source, value, published)
        if key in seen:
            continue
        seen.add(key)
        relevant.append(dict(row, status=value, bulletin_row=len(relevant), matchup=game,
                             publication=published.isoformat(), retrieval=retrieved.isoformat(),
                             authority='official_league' if row.get('official') is True
                             and source.startswith(INJURY_HOST + '/') else 'advisory'))
    mapped = {row['bulletin_row']: row['fanduel_id'] for row in match_public(pool, relevant, slate=slate)}
    by_id, unmatched, out_of_scope = defaultdict(list), [], []
    for capture in relevant:
        pid = mapped.get(capture['bulletin_row'])
        info = {key: capture.get(key) for key in ('player', 'team', 'game', 'status', 'source', 'publication',
                                                 'retrieval', 'raw_sha256', 'authority')}
        if capture['matchup'] not in games:
            out_of_scope.append(info)
        elif not pid:
            unmatched.append(info)
        else:
            by_id[pid].append(info)

    players, states = [], {}
    for row in pool.itertuples():
        reports = by_id[row.fanduel_id]
        official = [item for item in reports if item['authority'] == 'official_league']
        newest_time = max((_timestamp(item['publication']) for item in official), default=None)
        newest = [item for item in official if _timestamp(item['publication']) == newest_time]
        statuses = {item['status'] for item in newest}
        value = ('conflicting_official' if len(statuses) > 1 else
                 next(iter(statuses), 'unknown'))
        advisory = {}
        for item in sorted(reports, key=lambda item: _timestamp(item['publication'])):
            if item['authority'] == 'advisory':
                advisory[item['source']] = item
        disagreement = [item for item in advisory.values()
                        if value != 'unknown' and item['status'] not in statuses]
        flagged = {'O': 'out', 'OUT': 'out', 'Q': 'questionable', 'D': 'doubtful',
                   'GTD': 'gtd'}.get(row.injury_flag)
        fresh = newest_time is not None and cutoff - newest_time <= timedelta(hours=6)
        uncertainty = {'questionable', 'doubtful', 'gtd', 'conflicting_official'}
        reviewable = uncertainty | OFFICIAL_OUT
        reasons = []
        if value in reviewable:
            reasons.append('official_' + value if fresh else 'stale_official_' + value)
        if flagged and (not fresh or value not in {'available', 'probable', flagged}):
            reasons.append('unresolved_fanduel_' + flagged)
        if not fresh or value in uncertainty:
            for item in advisory.values():
                if (item['source'].startswith('https://') and provider_family(item['source'])
                        and item['status'] in reviewable
                        and cutoff - _timestamp(item['publication']) <= timedelta(hours=6)):
                    reasons.append('advisory_' + item['status'])
        if fresh and value == 'available':
            reasons = [reason for reason in reasons if not reason.startswith('unresolved_fanduel_')]
        states[row.fanduel_id] = value
        game = matchup_key(row.game)
        players.append(dict(fanduel_id=row.fanduel_id, player=row.fanduel_name, team=row.team, game=row.game,
                            official_status=value, latest_official=newest, advisory=list(advisory.values()),
                            advisory_conflicts=disagreement, contest_flag=flagged,
                            contest_flag_conflict=bool(flagged and statuses and flagged not in statuses),
                            no_current_league_confirmation=not fresh, availability_review=bool(reasons),
                            availability_review_reasons=sorted(set(reasons)),
                            availability_action=('verify_open_game_status' if game not in started else 'locked_review_only')
                            if reasons else None,
                            prior_report_count=len(official) - len(newest), locked=game in started,
                            daily_identity=row.identity_match))
    starter_scope = audit_starters(pool.assign(prelock_status=pool.fanduel_id.map(states)),
                                   notes, schedule, slate=slate, checked_at=cutoff,
                                   freshness_minutes=starter_freshness)
    expected = []
    for row in expected_starters:
        when = _timestamp(row.get('retrieved_at'))
        if (when is not None and cutoff - timedelta(minutes=starter_freshness) <= when <= cutoff
                and matchup_key(row.get('game', '')) in games
                and row.get('slate_date') == slate.isoformat()):
            expected.append({**row, 'confirmed': False})
    roster = {row['fanduel_id']: row for row in players}
    known_entries = []
    for row in entered:
        player = roster.get(row['fanduel_id'])
        if player is None:
            raise ValueError('Availability entry contains an unknown contest ID.')
        known_entries.append(dict(row, locked=player['locked'], official_status=player['official_status'],
                                  contest_flag=player['contest_flag'],
                                  availability_review=player['availability_review'],
                                  availability_review_reasons=player['availability_review_reasons'],
                                  availability_action=player['availability_action']))
    return dict(slate_date=slate.isoformat(), cutoff=cutoff.isoformat(), players=players,
                official_out=[r['fanduel_id'] for r in players if r['official_status'] in OFFICIAL_OUT],
                uncertainty=[r['fanduel_id'] for r in players if r['official_status'] in
                             {'questionable', 'doubtful', 'gtd', 'conflicting_official'}
                             or r['contest_flag'] in {'questionable', 'doubtful', 'gtd'}],
                reported_clears=[r['fanduel_id'] for r in players if r['official_status'] == 'available'
                                 and not r['no_current_league_confirmation']],
                reported_probable=[r['fanduel_id'] for r in players if r['official_status'] == 'probable'
                                   and not r['no_current_league_confirmation']],
                unmatched_reports=unmatched, outside_contest_games=out_of_scope,
                starters=starter_scope, expected_starters=expected,
                supplied_entries=known_entries, implicit_active=False)
