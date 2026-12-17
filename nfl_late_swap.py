"""Review an entered NFL classic roster using exact kickoff and score evidence."""
from collections import Counter, defaultdict
from base64 import b64decode
import csv
from hashlib import sha256
from io import StringIO
import json
from time import monotonic
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from nfl_daily_audit import game
from nfl_full_pool_challenger import SETTINGS, _solve
from nfl_projection_review import stamp
from nfl_roster_evidence import ROSTER_SELECTABLE, provisional_player

SLOTS = ('QB', 'RB1', 'RB2', 'WR1', 'WR2', 'WR3', 'TE', 'FLEX', 'DEF')
FANDUEL_SLOTS = tuple(slot.rstrip('123') for slot in SLOTS)
ET = ZoneInfo('America/New_York')
ESPN_SCHEDULE = 'https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates={date}&limit=100'


def entered_slots(raw):
    """Read one exact entered roster in native order, including duplicate slots."""
    rows = list(csv.reader(StringIO(raw.decode('utf-8-sig'))))
    if len(rows) == 2 and tuple(rows[0]) == FANDUEL_SLOTS and len(rows[1]) == len(SLOTS):
        return dict(zip(SLOTS, (row.split(':', 1)[0].strip() for row in rows[1]), strict=True))
    if rows and rows[0] in (['slot', 'player_id'], ['slot', 'id']) and all(len(row) == 2 for row in rows[1:]):
        ordered = dict(rows[1:])
        if len(rows) == len(SLOTS) + 1 and set(ordered) == set(SLOTS):
            return {slot: ordered[slot] for slot in SLOTS}
    raise ValueError('Supply one entered NFL classic lineup with all nine exact slots and player IDs.')


def verified_kickoffs(raw, games, *, cutoff, first_lock, replay=False):
    """Bind scheduled locks to every contest matchup and actual observation time."""
    records = csv.DictReader(StringIO(raw.decode('utf-8-sig')))
    if records.fieldnames != ['game', 'kickoff_utc', 'source', 'observed_at']:
        raise ValueError('Expected game, kickoff_utc, source and observed_at CSV columns.')
    locks = {}
    for row in records:
        target = game(row['game'])
        source = urlsplit(row['source'])
        host = (source.hostname or '').removeprefix('www.')
        schedule_source = (host in {'nfl.com', 'espn.com', 'site.api.espn.com', 'nflverse.com'}
                           or host in {'github.com', 'raw.githubusercontent.com'}
                           and source.path.startswith('/nflverse/'))
        kickoff, seen = stamp(row['kickoff_utc']), stamp(row['observed_at'])
        if (target not in games or target in locks or source.scheme != 'https' or not schedule_source
                or source.username or source.password or (seen > cutoff and not replay)
                or kickoff.astimezone(ET).date() != first_lock.astimezone(ET).date()):
            raise ValueError('Schedule has an unknown matchup, duplicate, source or unavailable observation.')
        locks[target] = kickoff
    if set(locks) != set(games) or min(locks.values()) != first_lock:
        raise ValueError('The schedule must cover the exact contest and match its first lock.')
    if not first_lock <= cutoff < max(locks.values()):
        raise ValueError('Late swap requires a started game and a remaining open game.')
    return locks


def schedule_events(capture, games, slate):
    """Reparse the original dated schedule kept in the authorized bridge packet."""
    if not isinstance(capture, dict) or capture.get('source') != ESPN_SCHEDULE.format(date=slate.replace('-', '')):
        raise ValueError('The bridge did not contain a verified NFL schedule for this date.')
    encoded = capture.get('payload_b64')
    if not isinstance(encoded, str) or len(encoded) > 2_000_000:
        raise ValueError('Invalid schedule capture size.')
    raw = b64decode(encoded, validate=True)
    if sha256(raw).hexdigest() != capture.get('sha256'):
        raise ValueError('Original schedule does not match its capture checksum.')
    received = stamp(capture['observed_at'])
    matches = []
    for event in json.loads(raw)['events']:
        competition, = event['competitions']
        teams = {row['homeAway']: row['team']['abbreviation'] for row in competition['competitors']}
        if set(teams) != {'home', 'away'}:
            continue
        matchup = game(f"{teams['away']}@{teams['home']}")
        if matchup not in games:
            continue
        kickoff = stamp(event['date'])
        if (kickoff.astimezone(ET).date().isoformat() != slate or stamp(competition['date']) != kickoff
                or competition['status']['type']['state'] in {'in', 'post'} and kickoff > received):
            raise ValueError('Published schedule and game status disagree on the kickoff.')
        matches.append((matchup, kickoff, competition))
    return received, matches


def schedule_csv(capture, games, slate):
    received, matches = schedule_events(capture, games, slate)
    output = StringIO(newline='')
    writer = csv.writer(output)
    writer.writerow(['game', 'kickoff_utc', 'source', 'observed_at'])
    for matchup, kickoff, _ in matches:
        writer.writerow([matchup, kickoff.isoformat(), capture['source'], received.isoformat()])
    return output.getvalue().encode()


def validate_roster(entries, players, cap):
    if tuple(entries) != SLOTS or len(set(entries.values())) != len(SLOTS):
        raise ValueError('NFL classic roster slots and players must be unique and in exact order.')
    if any(pid not in players or pos not in players[pid]['roster_eligibility']
           for pos, pid in zip(FANDUEL_SLOTS, entries.values(), strict=True)):
        raise ValueError('A roster player or slot disagrees with the original FanDuel contest.')
    clubs = Counter(players[pid]['team'] for pid in entries.values())
    salary = sum(players[pid]['salary'] for pid in entries.values())
    if salary > cap or len(clubs) < 3 or max(clubs.values()) > 4:
        raise ValueError('Roster violates the NFL classic salary cap or team constraints.')
    return salary


def propose_swap(original, refreshed, prior, *, entries, lock_times, cutoff, salary_cap,
                 allow_provisional=False, work_deadline=None):
    """Freeze locked seats and reoptimize only the reviewed open-game pool."""
    players = {r['player_id']: r for r in original}
    before_salary = validate_roster(entries, players, salary_cap)
    locked = {slot: pid for slot, pid in entries.items() if lock_times[game(players[pid]['game'])] <= cutoff}
    if len(locked) == len(SLOTS):
        return dict(status='all_entered_slots_locked', locked_slots=locked, changes=[])
    freeze = {row['player_id']: row for row in prior['accepted_players']}
    missing = set(locked.values()) - freeze.keys()
    if missing:
        return dict(status='locked_original_projection_unavailable', blocked_ids=sorted(missing),
                    locked_slots=locked, changes=[])
    roster = {r['player_id']: r['decision'] for r in refreshed['roster_review']['rows']}
    current = {r['player_id']: r for r in refreshed['accepted_players'] if r['player_id'] in players
               and lock_times[game(players[r['player_id']]['game'])] > cutoff
               and (roster.get(r['player_id']) in ROSTER_SELECTABLE
                    or (allow_provisional and r.get('availability_phase') == 'provisional_pending'
                        and provisional_player(players[r['player_id']], roster.get(r['player_id']))))}
    eligible = {**current, **{pid: freeze[pid] for pid in locked.values()}}
    rows = [{**row, **{k: players[pid][k] for k in ('salary', 'team', 'game', 'roster_eligibility', 'positions')}}
            for pid, row in sorted(eligible.items())]
    fixed = {pid: slot.rstrip('123') for slot, pid in locked.items()}
    solver_seconds = SETTINGS['review_solver_seconds']
    if work_deadline is not None:
        solver_seconds = min(solver_seconds, work_deadline - monotonic())
    result = _solve(rows, False, salary_cap, (), 8, set(), solver_seconds, fixed=fixed)
    if result['status'] != 'optimal':
        return dict(status='no_proven_legal_swap', solver_status=result['status'], locked_slots=locked,
                    unlocked_reviewed_players=len(current), changes=[])
    by_position = defaultdict(list)
    for entry in result['entries']:
        if entry['id'] not in fixed:
            by_position[entry['slot'].rstrip('123')].append(entry['id'])
    proposed = dict(locked)
    # Preserve unchanged open seats first so an equivalent RB/WR assignment
    # does not appear as an unnecessary swap in the operator's comparison.
    for slot, pid in entries.items():
        available = by_position[slot.rstrip('123')]
        if slot not in locked and pid in available:
            proposed[slot] = pid
            available.remove(pid)
    proposed = {slot: proposed[slot] if slot in proposed else by_position[slot.rstrip('123')].pop(0)
                for slot in SLOTS}
    new_salary = validate_roster(proposed, players, salary_cap)
    if new_salary != result['salary'] or any(proposed[slot] != pid for slot, pid in locked.items()):
        raise RuntimeError('Proposed swap does not preserve every locked seat and the verified salary.')
    before_score = (sum(eligible[pid]['projection_fd'] for pid in entries.values())
                    if set(entries.values()) <= eligible.keys() else None)
    changes = [dict(slot=slot, remove_id=entries[slot], add_id=pid,
                    remove_player=players[entries[slot]]['player'], add_player=players[pid]['player'],
                    remove_kickoff=lock_times[game(players[entries[slot]]['game'])].isoformat(),
                    add_kickoff=lock_times[game(players[pid]['game'])].isoformat())
               for slot, pid in proposed.items() if entries[slot] != pid]
    receipt = dict(status='proposed' if changes else 'no_change', locked_slots=locked, proposed_entries=proposed,
                before_salary=before_salary, proposed_salary=new_salary, before_reviewed_fd=before_score,
                proposed_reviewed_fd=result['projected_fd'], unlocked_reviewed_players=len(current),
                held_current_ids=sorted(set(entries.values()) - eligible.keys()), changes=changes)
    if allow_provisional:
        pending = sorted(pid for pid in proposed.values() if pid in current
                         and current[pid].get('availability_phase') == 'provisional_pending')
        receipt['provisional_open_game_ids'] = pending
        receipt['open_game_availability_verified'] = not pending
    return receipt
