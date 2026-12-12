from datetime import date, datetime

import pandas as pd
import pytest

from nba_prelock_availability_receipt import audit_starters
from slate_research import RW_LINEUPS

DAY = date(2026, 11, 30)
TIP = '2026-12-01T00:00:00Z'
CAPTURE = '2026-11-30T23:55:00Z'
CHECK = '2026-11-30T23:57:00Z'
GAME = dict(awayTeam=dict(teamTricode='DEN'), homeTeam=dict(teamTricode='DET'), gameTimeUtc=TIP, gameStatus=1)
POOL = [dict(fanduel_id=f'137373-{i}', fanduel_name=f'Player {chr(65+i)}', team='DET', game='DEN@DET',
             prelock_status='') for i in range(5)]
NOTES = [dict(player=row['fanduel_name'], team='DET', game='DEN@DET', source=RW_LINEUPS,
              observed_at=CAPTURE, retrieved_at=CAPTURE, official=True, starter='starter') for row in POOL]


@pytest.mark.parametrize('notes,schedule,check,reason', [
    (NOTES, [GAME], CHECK, None),
    (NOTES[:4], [GAME], CHECK, 'incomplete_or_ambiguous_starter_identities'),
    ([*NOTES, NOTES[0]], [GAME], CHECK, 'incomplete_or_ambiguous_starter_identities'),
    (NOTES, [GAME], TIP, 'scheduled_or_reported_start_reached'),
    (NOTES, [dict(GAME, gameStatus=2)], CHECK, 'scheduled_or_reported_start_reached'),
    (NOTES, [GAME, GAME], CHECK, 'schedule_missing_or_ambiguous'),
    (NOTES, [GAME], '2026-11-30T23:54:00Z', 'no_fresh_pretip_provider_capture'),
    ([dict(row, retrieved_at='2026-11-30T23:45:00Z') for row in NOTES], [GAME], CHECK,
     'no_fresh_pretip_provider_capture'),
    ([dict(row, observed_at='2026-11-30T23:45:00Z') for row in NOTES], [GAME], CHECK,
     'no_fresh_pretip_provider_capture'),
    ([dict(row, observed_at='2026-11-30T23:56:00Z') for row in NOTES], [GAME], CHECK,
     'no_fresh_pretip_provider_capture'),
    ([dict(row, observed_at=None) for row in NOTES], [GAME], CHECK, 'no_fresh_pretip_provider_capture'),
    ([dict(row, slate_date='2026-11-29') for row in NOTES], [GAME], CHECK, 'no_fresh_pretip_provider_capture'),
    ([dict(row, source='Manual upload') for row in NOTES], [GAME], CHECK, 'no_fresh_pretip_provider_capture'),
])
def test_starter_coverage_records_only_fresh_exact_provider_lists(notes, schedule, check, reason):
    report = audit_starters(pd.DataFrame(POOL), notes, schedule, slate=DAY,
                            checked_at=datetime.fromisoformat(check), freshness_minutes=5)
    assert report['teams'][0]['reasons'] == ([reason] if reason else [])
    assert report['confirmed_teams'] == int(reason is None)
    assert report['final_entry_certified'] is False


def test_fresh_confirmed_starters_keep_distinct_observation_and_retrieval_times():
    notes = [dict(row, retrieved_at=CHECK) for row in NOTES]
    report = audit_starters(pd.DataFrame(POOL), notes, [GAME], slate=DAY,
                            checked_at=datetime.fromisoformat(CHECK), freshness_minutes=5)
    assert report['confirmed_teams'] == 1
    assert report['teams'][0]['observed_at'] == datetime.fromisoformat(CAPTURE).isoformat()
    assert report['teams'][0]['retrieved_at'] == datetime.fromisoformat(CHECK).isoformat()


def test_reported_starter_with_out_conflict_requires_review():
    pool = pd.DataFrame(POOL)
    pool.loc[0,'prelock_status'] = 'out'
    report = audit_starters(pool, NOTES, [GAME], slate=DAY,
                            checked_at=datetime.fromisoformat(CHECK), freshness_minutes=5)
    assert report['teams'][0]['reasons'] == ['starter_conflicts_with_reviewed_out_status']
    assert report['teams'][0]['conflicting_ids'] == ['137373-0']


def test_last_verified_pretip_five_survives_lock_and_incomplete_refresh():
    import json

    from nba_prelock_availability_receipt import preserve_pretip_starters

    data = pd.DataFrame(POOL)
    def result(notes, check):
        return audit_starters(data, notes, [GAME], slate=DAY,
                              checked_at=datetime.fromisoformat(check), freshness_minutes=5)

    initial = preserve_pretip_starters(result(NOTES, CHECK))
    incomplete = [dict(row, retrieved_at=CHECK) for row in NOTES[:4]]
    assert preserve_pretip_starters(result(incomplete, CHECK), json.dumps(initial)) == initial
    locked = result([], TIP)
    assert locked['confirmed_teams'] == 0
    assert preserve_pretip_starters(locked, json.dumps(initial)) == initial
    complete = [dict(row, retrieved_at=CHECK) for row in NOTES]
    later = preserve_pretip_starters(result(complete, CHECK), json.dumps(initial))
    assert later['teams'][0]['retrieved_at'] == datetime.fromisoformat(CHECK).isoformat()
    assert preserve_pretip_starters(result(NOTES, CHECK), json.dumps(later)) == later
    assert later['final_entry_certified'] is False
