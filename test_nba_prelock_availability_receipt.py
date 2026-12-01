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
              retrieved_at=CAPTURE, official=True, starter='starter') for row in POOL]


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
    ([dict(row, source='Manual upload') for row in NOTES], [GAME], CHECK, 'no_fresh_pretip_provider_capture'),
])
def test_starter_coverage_records_only_fresh_exact_provider_lists(notes, schedule, check, reason):
    report = audit_starters(pd.DataFrame(POOL), notes, schedule, slate=DAY,
                            checked_at=datetime.fromisoformat(check), freshness_minutes=5)
    assert report['teams'][0]['reasons'] == ([reason] if reason else [])
    assert report['confirmed_teams'] == int(reason is None)
    assert report['final_entry_certified'] is False


def test_reported_starter_with_out_conflict_requires_review():
    pool = pd.DataFrame(POOL)
    pool.loc[0,'prelock_status'] = 'out'
    report = audit_starters(pool, NOTES, [GAME], slate=DAY,
                            checked_at=datetime.fromisoformat(CHECK), freshness_minutes=5)
    assert report['teams'][0]['reasons'] == ['starter_conflicts_with_reviewed_out_status']
    assert report['teams'][0]['conflicting_ids'] == ['137373-0']
