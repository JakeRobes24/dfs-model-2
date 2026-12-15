"""Adversarial fixed-seat controls for the native NFL solver."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from nfl_daily_audit import audit_nfl_daily
from nfl_full_pool_challenger import optimize_reviewed_nfl
from nfl_late_swap import SLOTS, propose_swap, verified_kickoffs
from test_nfl_full_pool_challenger import classic


def test_late_swap_preserves_numbered_locked_seats_and_holds_unreviewed_players():
    contest, daily, review = classic()
    original = audit_nfl_daily(contest, daily, contest_id='137123', single_game=False)['players']
    initial = optimize_reviewed_nfl(contest, daily, **review, number=1)
    entered = {entry['slot']: entry['id'] for entry in initial['candidates'][0]['entries']}
    entries = {slot: entered[slot] for slot in SLOTS}
    now = datetime(2026, 11, 26, 20, tzinfo=timezone.utc)
    locks = {'KC@BUF': now, 'MIA@NYJ': now + timedelta(hours=1)}
    refreshed = deepcopy(initial['review'])
    refreshed['roster_review'] = {'rows': [dict(player_id=p['player_id'], decision='confirmed_active')
                                           for p in refreshed['accepted_players']]}
    players = {p['player_id']: p for p in original}
    locked = {seat: pid for seat, pid in entries.items() if players[pid]['game'] == 'KC@BUF'}
    assert locked
    opened = next(pid for slot, pid in entries.items() if slot not in locked)
    replacement = '137123-20'
    players[replacement] = dict(players[opened], player_id=replacement, player='Late alternative')
    original.append(players[replacement])
    refreshed['accepted_players'].append(dict(next(p for p in refreshed['accepted_players']
                                                  if p['player_id'] == opened), player_id=replacement))
    refreshed['roster_review']['rows'].append(dict(player_id=replacement, decision='confirmed_active'))
    next(row for row in refreshed['roster_review']['rows']
         if row['player_id'] == opened)['decision'] = 'confirmed_inactive'
    result = propose_swap(original, refreshed, initial['review'], entries=entries, lock_times=locks,
                          cutoff=now, salary_cap=60000)
    assert result['status'] == 'proposed'
    assert result['locked_slots'] == locked
    assert all(result['proposed_entries'][s] == pid for s, pid in locked.items())
    assert any(change['remove_id'] == opened and change['add_id'] == replacement for change in result['changes'])
    assert all(players[p['add_id']]['game'] == 'MIA@NYJ' for p in result['changes'])
    for row in refreshed['roster_review']['rows']:
        row['decision'] = 'unresolved_requires_game_day_evidence'
    held = propose_swap(original, refreshed, initial['review'], entries=entries, lock_times=locks,
                        cutoff=now, salary_cap=60000)
    assert held['status'] == 'no_proven_legal_swap' and held['changes'] == []
    for row in refreshed['accepted_players']:
        row['availability_phase'] = 'provisional_pending'
    next(row for row in refreshed['roster_review']['rows']
         if row['player_id'] == opened)['decision'] = 'confirmed_inactive'
    mixed = propose_swap(original, refreshed, initial['review'], entries=entries, lock_times=locks,
                         cutoff=now, salary_cap=60000, allow_provisional=True)
    assert mixed['locked_slots'] == locked and mixed['proposed_salary'] <= 60000
    assert mixed['status'] == 'proposed' and replacement in mixed['provisional_open_game_ids']
    assert not mixed['open_game_availability_verified']
    assert opened not in mixed['proposed_entries'].values()
    corrupted = dict(entries, RB1=entries['QB'])
    with pytest.raises(ValueError, match='unique'):
        propose_swap(original, refreshed, initial['review'], entries=corrupted, lock_times=locks,
                     cutoff=now, salary_cap=60000)


def test_complete_known_kickoffs_required_and_future_schedule_cannot_validate_live():
    now = datetime(2026, 12, 6, 19, tzinfo=timezone.utc)
    first = now-timedelta(hours=1)
    rows = ('game,kickoff_utc,source,observed_at\n'
            f'KC@BUF,{first.isoformat()},https://www.nfl.com/schedules/,2026-12-06T17:00:00+00:00\n'
            'MIA@NYJ,2026-12-06T21:05:00+00:00,https://site.api.espn.com/apis/site,2026-12-06T19:01:00+00:00\n')
    with pytest.raises(ValueError, match='unavailable observation'):
        verified_kickoffs(rows.encode(), {'KC@BUF','MIA@NYJ'}, cutoff=now, first_lock=first)
    assert set(verified_kickoffs(rows.encode(), {'KC@BUF','MIA@NYJ'}, cutoff=now, first_lock=first,
                                 replay=True)) == {'KC@BUF','MIA@NYJ'}
    with pytest.raises(ValueError, match='exact contest'):
        verified_kickoffs(rows.encode(), {'KC@BUF','MIA@NYJ','BAL@CLE'}, cutoff=now, first_lock=first, replay=True)
