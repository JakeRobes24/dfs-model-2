import pandas as pd
import pytest

from nba_projection_review import compare_frozen_projections


def test_error_comparison_uses_identical_rows_and_counts_only_verified_dnps_as_zero():
    replay = pd.DataFrame({
        'fanduel_id': ['1', '2', '3', '4', '5', '6'],
        'eligible': [True, True, True, True, True, False],
        'verified_outcome': ['played', 'did_not_play', 'needs_review', 'played', 'played', 'played'],
        'daily_points': [20, 10, 20, 24, 12, 20],
        'adjusted_fd_points': [25, 10, 100, None, 12, 999],
        'actual_points': [24, None, None, 24, 12, 20],
        'daily_minutes': [20, 10, 25, 20, 18, 20],
        'adjusted_minutes': [22, 10, 25, None, 18, 70],
        'actual_minutes': [21, None, None, 20, 19, 20],
    })
    result = compare_frozen_projections(replay).set_index(['Metric', 'Sample'])
    points = result.loc[('FanDuel points', 'All paired players')]
    assert points['Paired players'] == 3
    assert points['Eligible with verified outcome'] == 4
    assert points['DAILY MAE'] == pytest.approx(14 / 3)
    assert points['Adjusted MAE'] == pytest.approx(11 / 3)
    changed = result.loc[('FanDuel points', 'Changed projections')]
    assert changed['Paired players'] == 1 and changed['MAE improvement'] == 3
    minutes = result.loc[('Minutes', 'All paired players')]
    assert minutes['Paired players'] == 2
    assert minutes['DAILY MAE'] == minutes['Adjusted MAE'] == 1


def test_method_comparison_keeps_changed_groups_separate_and_ignores_legacy_methods():
    from nba_projection_review import compare_adjustment_methods

    saved = pd.DataFrame({
        'fanduel_id': ['a', 'b', 'c'],
        'eligible': True, 'verified_outcome': 'played',
        'daily_minutes': 20, 'adjusted_minutes': [22, 20, 20], 'actual_minutes': [22, 20, 20],
        'daily_points': 20, 'adjusted_fd_points': [22, 24, 20], 'actual_points': [22, 19, 21],
        'minutes_method': ['corroborated', 'DAILY', 'DAILY'], 'projection_method': ['minutes', 'blend', 'DAILY'],
    })
    assert compare_adjustment_methods(saved.drop(columns='projection_method')).empty
    report = compare_adjustment_methods(saved).set_index(['Metric', 'Points method'])
    assert report['Paired players'].eq(1).all()
    assert report.loc[('FanDuel points', 'minutes'), 'MAE improvement'] == 2
    assert report.loc[('FanDuel points', 'blend'), 'MAE improvement'] == -4
    assert list(report.loc['Minutes'].index) == ['minutes']


def archive_diagnostic_fixture():
    from datetime import date
    day = date(2026, 11, 20)
    ids = [f'123-{i}' for i in range(10)]
    pool = pd.DataFrame(dict(fanduel_id=ids, fanduel_name=ids,
        team=['BOS']*3+['NYK']*3+['CLE']*4, game=['BOS@NYK']*6+['CLE@ORL']*4,
        salary=5000, roster_eligibility='PG/SG/SF/PF/C/G/F/F/C/UTIL',
        eligible=True, prelock_status='', prelock_starter='', projected_minutes=20,
        projected_fd_points=20, adjusted_minutes=24, adjusted_fd_points=24,
        daily_baseline_usable=[True]*4+[False]+[True]*5,
        replay_captured_at_utc='2026-11-20T23:00:00Z',
        replay_cutoff_utc='2026-11-21T00:00:00Z',
        replay_scheduled_tip_utc='2026-11-21T00:00:00Z',
        replay_schedule_source='https://www.nba.com/games?date=2026-11-20',
        replay_before_full_slate_tip=True, replay_timing='before_scheduled_tip',
        replay_contest_sha256='a'*64, replay_daily_sha256='b'*64,
        replay_evidence_json='[]'))
    actual = pool[['fanduel_id', 'team', 'game']].copy()
    actual = actual.assign(outcome='Played', nba_source='NBA final box',
                           nba_actual_minutes=24., nba_fd_points=24.,
                           recorded_fd_points=24., actual_comparison='Agrees')
    actual.loc[0, ['nba_fd_points', 'recorded_fd_points']] = -1
    actual.loc[1, 'outcome'] = 'Did not play'
    actual.loc[1, ['nba_actual_minutes', 'nba_fd_points', 'recorded_fd_points']] = None
    actual.loc[2, ['recorded_fd_points', 'actual_comparison']] = [25., 'Differs']
    actual.loc[3, 'nba_source'] = ''
    return pool, actual, day


def test_archive_diagnostic_adapter_preserves_support_and_provenance():
    import json
    from nba_projection_review import grade_archive_diagnostics
    pool, actual, day = archive_diagnostic_fixture()
    before, before_actual = pool.copy(deep=True), actual.copy(deep=True)
    report = grade_archive_diagnostics(pool, actual, day, '123', compatible_workload=True)
    assert report['pool_n'] == 10
    assert report['unresolved_ids'] == ['123-2', '123-3']
    assert report['conflicting_outcome_ids'] == ['123-2']
    assert report['verified_nonparticipant_n'] == 1
    assert report['verified_played_n'] == 7
    assert report['nba_value_diagnostics']['all_played']['all']['outcomes']['n'] == 6
    assert report['workload_diagnostics']['all_played']['n'] == 6
    assert report['workload_diagnostics']['rows'][0]['actual_points'] == -1
    assert report['workload_diagnostics']['excluded'] == {'123-4': 'missing_or_out_of_range_component'}
    assert not report['reconciliation_complete']
    assert report['archive_scope']['contest_input_sha256'] == 'a'*64
    assert 'nba_entry_diagnostics' not in report
    assert 'workload_diagnostics' not in grade_archive_diagnostics(pool, actual, day, '123')
    json.dumps(report, allow_nan=False)
    pd.testing.assert_frame_equal(pool, before)
    pd.testing.assert_frame_equal(actual, before_actual)


def test_archive_diagnostic_adapter_checks_entry_legality_and_keeps_partial_totals_unknown():
    from model import SLOTS
    from nba_projection_review import grade_archive_diagnostics
    pool, actual, day = archive_diagnostic_fixture()
    entries = pd.DataFrame(dict(entry_id=['A']*9+['B']*9,
        group=['model']*9+['personal']*9, source='final entry receipt', slot=SLOTS*2,
        fanduel_id=pool.fanduel_id.iloc[:9].tolist()+pool.fanduel_id.iloc[1:].tolist()))
    report = grade_archive_diagnostics(pool, actual, day, '123', submitted_entries=entries)
    groups = report['nba_entry_diagnostics']['groups']
    assert set(groups) == {'model', 'personal'}
    assert groups['model']['entries'][0]['actual_total'] is None
    assert groups['model']['entries'][0]['source'] == 'final entry receipt'
    assert groups['model']['entries'][0]['unresolved_ids'] == ['123-2', '123-3']
    assert groups['model']['entries'][0]['salary_total'] == 45000
    for invalid in (entries.iloc[:-1], entries.assign(group='candidate'),
                    entries.assign(source=''), entries.assign(slot='PG')):
        with pytest.raises(ValueError):
            grade_archive_diagnostics(pool, actual, day, '123', submitted_entries=invalid)


def test_archive_diagnostic_adapter_rejects_bad_timing_identity_and_detects_unlabelled_conflicts():
    from nba_projection_review import grade_archive_diagnostics
    pool, actual, day = archive_diagnostic_fixture()
    with pytest.raises(ValueError, match='before every game'):
        grade_archive_diagnostics(pool.assign(replay_timing='at_or_after_cutoff'), actual, day, '123')
    with pytest.raises(ValueError, match='identity'):
        grade_archive_diagnostics(pool, actual.assign(team='LAL'), day, '123')
    actual.loc[2, 'actual_comparison'] = ''
    assert grade_archive_diagnostics(pool, actual, day, '123')['conflicting_outcome_ids'] == ['123-2']


def test_archive_and_replay_grade_the_same_verified_box_support():
    from nba_projection_diagnostics import decompose_played_errors
    from nba_projection_review import grade_archive_diagnostics
    from slate_replay_capture import build_replay_rows

    pool, actual, day = archive_diagnostic_fixture()
    actual.loc[2, 'actual_comparison'] = ''  # The recorded points still disagree.
    actual.loc[3, 'nba_source'] = '   '
    actual.loc[5, 'nba_actual_minutes'] = 0  # A played outcome needs positive minutes.
    actual.loc[6, ['outcome', 'nba_fd_points', 'recorded_fd_points']] = ['Did not play', 0., 0.]
    actual.loc[7, ['outcome', 'nba_actual_minutes']] = ['Did not play', None]  # Nonzero DNP scores.
    actual.loc[8, 'actual_comparison'] = ' differs '
    before = actual.copy(deep=True)

    replay = build_replay_rows(pool, actual, day).set_index('fanduel_id', drop=False)
    report = grade_archive_diagnostics(pool, actual, day, '123')
    assert report['unresolved_ids'] == replay.index[replay.verified_outcome.eq('needs_review')].tolist()
    assert report['unresolved_ids'] == ['123-2', '123-3', '123-5', '123-6', '123-7', '123-8']
    assert report['conflicting_outcome_ids'] == ['123-2', '123-7', '123-8']
    assert report['verified_played_n'] == 3 and report['verified_nonparticipant_n'] == 1
    assert replay.loc[report['unresolved_ids'], ['actual_minutes', 'actual_points']].isna().all().all()
    assert replay.loc['123-2', 'recorded_fd_points'] == 25
    assert replay.loc['123-0', 'actual_points'] == -1
    attribution = decompose_played_errors(replay)
    assert set(attribution.fanduel_id) == {'123-0', '123-9'}  # 123-4 has unusable DAILY.
    assert attribution.loc[attribution.fanduel_id.eq('123-0'), 'point_error'].tolist() == [21, 25]
    pd.testing.assert_frame_equal(actual, before)
