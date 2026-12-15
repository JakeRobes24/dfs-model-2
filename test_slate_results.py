from datetime import date, timedelta
from io import BytesIO
import json
from unittest.mock import patch

import pandas as pd
import pytest

from history_intake import load_slate_packet, make_submission
from slate_results import collect_final_boxes, compare_results
from slate_results_ui import lineup_review

DAY = date(2026, 11, 18)


def player(person, name, **fields):
    first, last = name.split(' ', 1)
    return dict(personId=person, firstName=first, familyName=last, **fields)


def pool():
    return pd.DataFrame([
        dict(fanduel_id=f'123-{number}', fanduel_name=name, team='DET', game=game,
             salary=5000, position='SF', adjusted_fd_points=17, adjusted_minutes=20)
        for number, name, game in [(1, 'Ronald Holland', 'DET@NOP'), (2, 'Same Name', 'DET@NOP'),
                                   (3, 'Missing Player', 'DET@NOP'), (4, 'Other Player', 'DET@BOS')]
    ])


def box():
    return dict(gameId='0022600258', gameStatus=3, gameTimeUTC='2026-11-19T00:00:00Z',
                awayTeam=dict(teamTricode='DET', players=[
                    player(1, 'Ronald Holland II', statistics=dict(minutes='20:30', points=10,
                           reboundsTotal=4, assists=3, steals=1, blocks=0, turnovers=2)),
                    player(2, 'Same Name', comment='DNP - Injury'),
                    player(3, 'Same Name', comment='DNP - Injury'),
                ]), homeTeam=dict(teamTricode='NOP', players=[]))


def complete_box(*, period=4, day=DAY, game_id='0022600258', away='DET', home='NOP'):
    from datetime import datetime, time, timezone

    game_time = datetime.combine(day, time(23), timezone.utc).isoformat()
    game = dict(gameId=game_id, gameStatus=3, gameStatusText='Final', gameClock='PT00M00.00S', period=period,
                gameTimeUTC=game_time)
    # Six player-minute totals independently sum to each team's complete playing time.
    minutes = 5 * (48 + 5 * (period - 4))
    clocks = [minutes // 6 + (index < minutes % 6) for index in range(6)]
    for index, (side, team) in enumerate((('awayTeam', away), ('homeTeam', home)), 1):
        players = [player(index * 100 + i, f'{team} Player {i}', played='1',
                          statistics=dict(minutes=f'PT{clock}M00.00S', points=15 + index,
                                          reboundsTotal=4, assists=3, steals=0, blocks=0, turnovers=2))
                   for i, clock in enumerate(clocks)]
        game[side] = dict(teamId=index, teamTricode=team, score=sum(r['statistics']['points'] for r in players),
                          players=players)
    return game


def test_results_separate_conflict_and_unknown():
    result, finals = compare_results(pool(), DAY, [(box(), 'NBA box')], {'123-1': 21.1})
    assert finals == {'DET/NOP'}
    assert result.outcome.tolist() == ['Played', 'Needs review', 'Needs review', 'Final box unavailable']
    assert result.nba_actual_minutes.iloc[0] == 20.5
    assert result.nba_fd_points.iloc[0] == 20.3
    assert result.recorded_fd_points.iloc[0] == 21.1
    assert result.actual_comparison.iloc[0] == 'Differs'
    assert result.nba_fd_points.iloc[1:].isna().all()
    assert result.nba_person_id.tolist() == ['1', '', '', '']
    assert result.nba_game_id.tolist() == ['0022600258'] * 3 + ['']
    assert result.nba_identity_slate_date.eq(DAY.isoformat()).all()
    assert result.nba_identity_status.tolist() == [
        'verified_nba_person', 'ambiguous_nba_identity', 'nba_identity_unresolved', 'final_box_unavailable']


def test_box_crosswalk_checks_effective_date_team_game_and_unique_provider_id():
    traded_day = DAY + timedelta(days=2)
    original = box()
    later = complete_box(day=traded_day, game_id='0022600259', away='NYK', home='BOS')
    later['awayTeam']['players'][0] = dict(later['awayTeam']['players'][0], personId=1,
                                         firstName='Ronald', familyName='Holland II')
    prior_roster = pool().head(1)
    next_roster = prior_roster.assign(fanduel_id='456-1', team='NYK', game='NYK@BOS')
    later_source = 'https://www.nba.com/game/nyk-vs-bos-0022600259/box-score'
    result, finals = compare_results(next_roster, traded_day, [(later, later_source)], {})
    assert finals == {'BOS/NYK'}
    assert result.loc[0, 'fanduel_id'] == '456-1' and result.loc[0, 'nba_person_id'] == '1'
    assert result.loc[0, 'nba_game_id'] == '0022600259' and result.loc[0, 'nba_source'] == later_source
    assert result.loc[0, 'nba_identity_slate_date'] == traded_day.isoformat()

    stale, finals = compare_results(prior_roster, traded_day, [(original, 'NBA box')], {})
    assert not finals and stale.loc[0, 'outcome'] == 'Final box unavailable'
    wrong, _ = compare_results(next_roster.assign(team='BOS'), traded_day, [(later, later_source)], {})
    assert wrong.loc[0, 'nba_identity_status'] == 'nba_identity_unresolved'

    duplicate = pd.concat([prior_roster, prior_roster.assign(fanduel_id='123-8')], ignore_index=True)
    conflict, _ = compare_results(duplicate, DAY, [(original, 'NBA box')], {})
    assert conflict.nba_identity_status.eq('ambiguous_contest_identity').all()
    assert conflict.nba_person_id.eq('').all() and conflict.nba_fd_points.isna().all()


def test_collection_requires_final_correct_game_and_date():
    correct = complete_box()
    with patch('slate_results.games_for_date', return_value=[correct]), patch(
        'slate_research.nba_page', return_value={'game': dict(correct, gameStatus=2)}
    ):
        assert collect_final_boxes(DAY, ('DET/NOP',)) == []
    with patch('slate_results.games_for_date', return_value=[correct]), patch(
        'slate_research.nba_page', return_value={'game': dict(correct, gameTimeUTC='2026-11-20T00:00:00Z')}
    ):
        assert collect_final_boxes(DAY, ('DET/NOP',)) == []
    with patch('slate_results.games_for_date', return_value=[correct]), patch(
        'slate_research.nba_page', return_value={'game': correct}
    ):
        assert collect_final_boxes(DAY, ('DET/NOP',))[0][0] == correct


def test_content_addressed_packet_checks_bytes_and_metadata():
    frame = pool().assign(projected_minutes=20, projected_fd_points=17, injury_flag='', roster_eligibility='SF')
    path, data = make_submission(frame, DAY)
    folder, filename = path.rsplit('/', 1)
    with patch('history_snapshot._request', return_value=BytesIO(data)):
        saved, lineups = load_slate_packet('test', 'a' * 40, folder, filename)
    assert saved.fanduel_id.tolist() == frame.fanduel_id.tolist()
    assert lineups is None
    tampered = json.dumps(dict(json.loads(data), contest_id='456')).encode()
    with patch('history_snapshot._request', return_value=BytesIO(tampered)):
        with pytest.raises(ValueError, match='checksum'):
            load_slate_packet('test', 'a' * 40, folder, filename)


def test_lineup_total_counts_confirmed_dnp_but_requires_all_other_results():
    ids = [f'123-{i}' for i in range(9)]
    lineups = pd.DataFrame({'lineup': 'A', 'fanduel_id': ids})
    results = pd.DataFrame({'fanduel_id': ids, 'projected_fd_points': 11, 'adjusted_fd_points': 10,
                            'nba_fd_points': [10] * 8 + [None], 'outcome': ['Played'] * 8 + ['Did not play']})
    row = lineup_review(lineups, results).iloc[0]
    assert row['NBA box-score FD'] == 80
    assert row['DAILY projection'] == 99
    assert row['Pre-lock projection'] == 90
    assert row['DAILY absolute error'] == 19
    assert row['Pre-lock absolute error'] == 10
    results.loc[0, 'projected_fd_points'] = None
    row = lineup_review(lineups, results).iloc[0]
    assert pd.isna(row['DAILY projection'])
    assert pd.isna(row['Pre-lock absolute error'])
    results.loc[0, 'projected_fd_points'] = 11
    results.loc[8, 'nba_fd_points'] = 5
    results.loc[8, 'outcome'] = 'Needs review'
    summary = lineup_review(lineups, results)
    assert pd.isna(summary.iloc[0]['NBA box-score FD'])
    assert pd.isna(summary.iloc[0]['DAILY absolute error'])
    assert summary.iloc[0]['Players still unresolved'] == 1


def test_new_actuals_preserves_recorded_and_unresolved_scores():
    from slate_results_ui import new_actuals
    results = pd.DataFrame({
        'fanduel_id': ['123-1', '123-2', '123-3', '123-4'],
        'outcome': ['Played', 'Did not play', 'Played', 'Needs review'],
        'nba_source': ['box', 'box', 'box', 'box'],
        'nba_actual_minutes': [20, None, 25, None],
        'nba_fd_points': [22, None, 30, None],
    })
    history = pd.DataFrame({'slate_date': [DAY.isoformat()], 'fanduel_id': ['123-3'],
                            'actual_minutes': [25], 'actual_fd_points': [33]})
    fresh = new_actuals(results, history, DAY)
    assert fresh.fanduel_id.tolist() == ['123-1', '123-2']
    assert fresh.actual_fd_points.tolist() == [22, 0]
    assert 'confirmed did not play' in fresh.actuals_source.iloc[1]


def test_official_components_preserve_zero_and_unknown():
    result,_=compare_results(pool(),DAY,[(box(),'NBA box')],{})
    assert result.loc[0,'nba_steals']==1
    assert result.loc[0,'nba_blocks']==0
    assert result.loc[0,'nba_turnovers']==2
    assert result.loc[1:,'nba_steals'].isna().all()


@pytest.mark.parametrize(('raw', 'expected'), [
    ('20:30', 20.5), ('PT20M30.00S', 20.5), ('PT20M30.50S', 20 + 30.5 / 60),
    ('PT20M', 20), ('PT30.50S', 30.5 / 60), ('PT60M00S', 60),
    ('00:00', None), ('PT00M00.00S', None), ('PT0S', None),
    ('PT', None), ('PT20M60S', None), ('20:60', None), ('PT61M', None),
    ('PT1H', None), ('PT-2M', None), ('PT20M30Sjunk', None), (20, None), (None, None),
])
def test_nba_explicit_duration_formats(raw, expected):
    from slate_research import played_minutes
    result = played_minutes(raw)
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected)


def test_iso_box_duration_preserves_points_and_rotation_identity():
    from slate_research import rotation_box_details, read_box
    original = box()
    updated = box()
    updated['awayTeam']['players'][0]['statistics']['minutes'] = 'PT20M30.00S'
    old, _ = compare_results(pool(), DAY, [(original, 'NBA box')], {})
    new, _ = compare_results(pool(), DAY, [(updated, 'NBA box')], {})
    pd.testing.assert_frame_equal(old, new)
    players = updated['awayTeam']['players']
    played, absent = rotation_box_details(players, [])
    old_played, old_absent = rotation_box_details(original['awayTeam']['players'], [])
    assert played == old_played and len(played) == 1
    assert absent == old_absent
    from unittest.mock import patch
    with patch('nba_matchup_context.team_box_context', return_value={}):
        left = read_box(original, 'NBA box')
        right = read_box(updated, 'NBA box')
    assert len(left) == len(right) == 1
    for field in ('minutes', 'player', 'nba_id', 'game', 'teammates_played', 'teammates_absent'):
        assert left[0][field] == right[0][field]


def test_zero_or_invalid_iso_duration_is_not_inferred_dnp():
    for raw in ('PT00M00.00S', 'PT20M60S', 'PT'):
        payload = box()
        payload['awayTeam']['players'][0]['statistics']['minutes'] = raw
        result, _ = compare_results(pool(), DAY, [(payload, 'NBA box')], {})
        assert result.loc[0, 'outcome'] == 'Needs review'
        assert pd.isna(result.loc[0, 'nba_fd_points'])
