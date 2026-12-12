import pytest
from nfl_reference_coverage import coverage_audit


def fixture():
    audit = dict(contest_id='1', contest_sha256='a', daily_sha256='b',
                 players=[dict(player_id='1-1', player='A', team='KC', game='KC@BUF',
                               positions=['RB'], salary=5100, status='', projection_fd=None),
                          dict(player_id='1-2', player='B', team='BUF', game='KC@BUF',
                               positions=['WR'], salary=8000, status='', projection_fd=0),
                          dict(player_id='1-3', player='C', team='KC', game='KC@BUF',
                               positions=['QB'], salary=8500, status='out', projection_fd=20)])
    cutoff = '2026-11-29T18:00:00+00:00'
    row = dict(player_id='1-1', team='KC', game='KC@BUF', position='RB', projection_fd=13,
               published_at='2026-11-29T10:00:00+00:00', observed_at='2026-11-29T11:00:00+00:00')
    report = dict(contest_id='1', contest_sha256='a', daily_sha256='b',
                  cutoff_utc=cutoff, rows=[row])
    return audit, report, cutoff


def test_missing_zero_out_and_group_counts():
    audit, report, cutoff = fixture()
    out = coverage_audit(audit, {'4for4': report}, cutoff_utc=cutoff)
    assert out['summary'] == dict(players=2, daily=1, missing_daily=1, timed_reference=1,
                                  missing_daily_with_timed_reference=1, missing_daily_without_timed_reference=0)
    assert out['players'][0]['daily_fd'] is None
    assert out['players'][1]['daily_fd'] == 0
    assert out['players'][2]['priority'] == 'contest unavailable'
    assert out['groups']['salary_band'][0]['missing_daily'] == 1
    assert not out['certified']


@pytest.mark.parametrize('problem', ['scope', 'duplicate', 'team', 'position', 'stale', 'future', 'ambiguous'])
def test_invalid_reference_cannot_fill_coverage(problem):
    audit, report, cutoff = fixture()
    row = report['rows'][0]
    if problem == 'scope':
        report['daily_sha256'] = 'other'
    elif problem == 'duplicate':
        report['rows'].append(dict(row))
    elif problem == 'team':
        row['team'] = 'BUF'
    elif problem == 'position':
        row['position'] = 'QB'
    elif problem == 'stale':
        row['published_at'] = '2026-11-27T10:00:00Z'
    elif problem == 'future':
        row['observed_at'] = '2026-11-29T19:00:00Z'
    elif problem == 'ambiguous':
        report['ambiguous_ids'] = ['1-1']
    out = coverage_audit(audit, {'4for4': report}, cutoff_utc=cutoff)
    assert out['summary']['missing_daily_without_timed_reference'] == 1
    assert out['players'][0]['reference_count'] == 0


def test_untimed_reference_and_median_not_consensus():
    audit, report, cutoff = fixture()
    row = report['rows'][0]
    tips = dict(report, rows=[dict(row, reference_fd=11, published_at=None)])
    prop = dict(report, rows=[dict(row, median_fd=12, kickoff='2026-11-29T18:00:00Z')])
    result = coverage_audit(audit, {'DailyFantasy.tips': tips, 'PropSims': prop}, cutoff_utc=cutoff)
    p = result['players'][0]
    assert p['reference_count'] == 2 and p['timed_reference_count'] == 1
    assert p['references']['PropSims']['kind'] == 'median'
    assert p['daily_fd'] is None


def test_no_cutoff_does_not_establish_timing():
    audit, report, _ = fixture()
    result = coverage_audit(audit, {'4for4': report})
    assert result['players'][0]['reference_count'] == 1
    assert result['players'][0]['timed_reference_count'] == 0


def test_checkpoint_retains_exact_scope_capture_on_blank_refresh():
    from nfl_reference_coverage import coverage_checkpoint, coverage_checkpoint_bytes
    audit, ref, cutoff = fixture()
    packet = coverage_checkpoint(audit, {'4for4':ref}, cutoff_utc=cutoff)
    resumed = coverage_checkpoint(audit, {}, previous=packet)
    assert coverage_checkpoint_bytes(resumed) == coverage_checkpoint_bytes(packet)
    assert resumed['audit']['summary']['timed_reference'] == 1

def test_checkpoint_never_transfers_capture_to_changed_original_files():
    from nfl_reference_coverage import coverage_checkpoint
    audit, ref, cutoff = fixture()
    packet = coverage_checkpoint(audit, {'4for4':ref}, cutoff_utc=cutoff)
    changed = dict(audit, daily_sha256='new')
    result = coverage_checkpoint(changed, {}, previous=packet)
    assert result['references'] == {}
    assert result['audit']['summary']['timed_reference'] == 0

def test_checkpoint_new_cutoff_is_not_old_reference_evidence():
    from nfl_reference_coverage import coverage_checkpoint
    audit, ref, cutoff = fixture()
    packet = coverage_checkpoint(audit, {'4for4':ref}, cutoff_utc=cutoff)
    changed = coverage_checkpoint(audit, {}, cutoff_utc='2026-11-29T18:01:00Z', previous=packet)
    assert changed['references'] == {}
    assert changed['audit']['summary']['timed_reference'] == 0

def test_checkpoint_records_full_pool_even_when_no_provider_is_captured():
    from nfl_reference_coverage import coverage_checkpoint, coverage_checkpoint_bytes
    import json
    audit, _, _ = fixture()
    result = coverage_checkpoint(audit, {})
    files = coverage_checkpoint_bytes(result)
    assert json.loads(files['nfl_source_attempts.json']) == {}
    rows = json.loads(files['nfl_player_coverage.json'])['players']
    assert {p['player_id'] for p in rows} == {'1-1','1-2','1-3'}
    assert not result['audit']['certified']
