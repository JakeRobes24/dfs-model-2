from urllib.error import HTTPError
from unittest.mock import Mock

import pandas as pd
import pytest

from nba_official_box import validate_final_box
from slate_research import load_final_box
from slate_results import collect_final_boxes, compare_results
from test_slate_results import DAY, complete_box, player


GAME_ID = '0022600258'


def test_final_box_reconciles_overtime_duration_and_live_data_participation():
    overtime = complete_box(period=5)
    overtime['gameStatusText'] = 'Final/OT'
    overtime['awayTeam']['players'].append(player(2000, 'Exact Dnp', played='0',
                                                  statistics={'minutes': 'PT00M00.00S'}))
    overtime['awayTeam']['players'].append(player(2001, 'Exact Inactive', played='0'))
    overtime['awayTeam']['inactives'] = [player(2001, 'Exact Inactive')]
    # Missing from the official roster, or present without an explicit flag, stays unresolved.
    overtime['awayTeam']['players'].append(player(2002, 'Exact Unknown', statistics={'minutes': '00:00'}))
    validate_final_box(overtime, DAY, GAME_ID, 'DET', 'NOP')
    pool = pd.DataFrame({'fanduel_id': ['123-1', '123-2', '123-3', '123-4'],
                         'fanduel_name': ['Exact Dnp', 'Exact Inactive', 'Exact Unknown', 'Missing Player'],
                         'team': 'DET', 'game': 'DET@NOP'})
    result, _ = compare_results(pool, DAY, [(overtime, 'Official box')], {})
    assert result.outcome.tolist() == ['Did not play', 'Did not play', 'Needs review', 'Needs review']
    with pytest.raises(ValueError, match='team time'):
        validate_final_box(dict(overtime, period=4), DAY, GAME_ID, 'DET', 'NOP')


def test_verified_player_can_have_signed_fanduel_total():
    game = complete_box()
    team = game['awayTeam']
    stats = team['players'][0]['statistics']
    team['score'] -= stats['points']
    stats.update(points=0, reboundsTotal=0, assists=0, turnovers=3)
    validate_final_box(game, DAY, GAME_ID, 'DET', 'NOP')
    pool = pd.DataFrame([dict(fanduel_id='123-1', fanduel_name='DET Player 0', team='DET', game='DET@NOP')])
    result, _ = compare_results(pool, DAY, [(game, 'Official box')], {})
    assert result.outcome.item() == 'Played'
    assert result.nba_fd_points.item() == -3


@pytest.mark.parametrize(('corruption', 'reason'), [
    ('wrong_game', 'requested official final'),
    ('preview', 'real final'),
    ('simulated', 'real final'),
    ('stale_source_date', 'ET date'),
    ('unfinished_clock', 'clock has not expired'),
    ('duplicate_player', 'Duplicate official player'),
    ('cross_team_player', 'appears for both teams'),
    ('wrong_team', 'team identity'),
    ('missing_scoring_field', 'scoring counts'),
    ('partial_team_minutes', 'team time'),
    ('wrong_final_score', 'final team score'),
    ('wrong_schedule_score', 'dated league schedule'),
    ('conflicting_inactive', 'inactive player identity'),
    ('contradictory_played_flag', 'player participation'),
    ('malformed_played_flag', 'participation flag'),
])
def test_official_final_gate_rejects_inconsistent_evidence(corruption, reason):
    game = complete_box()
    away = game['awayTeam']
    roster = away['players']
    first = roster[0]
    schedule = complete_box() if corruption == 'wrong_schedule_score' else None
    if corruption == 'wrong_game':
        game['gameId'] = '0022600259'
    elif corruption == 'preview':
        game['gameStatusText'] = 'Preview'
    elif corruption == 'simulated':
        game['gameSubtype'] = 'Simulation'
    elif corruption == 'stale_source_date':
        game['gameCode'] = '20261117/DETNOP'
    elif corruption == 'unfinished_clock':
        game['gameClock'] = 'PT00M03.00S'
    elif corruption == 'duplicate_player':
        roster.append(first)
    elif corruption == 'cross_team_player':
        game['homeTeam']['players'][0]['personId'] = first['personId']
    elif corruption == 'wrong_team':
        away['teamTricode'] = 'MIN'
    elif corruption == 'missing_scoring_field':
        first['statistics'].pop('turnovers')
    elif corruption == 'partial_team_minutes':
        first['statistics']['minutes'] = '38:00'
    elif corruption == 'wrong_final_score':
        away['score'] += 1
    elif corruption == 'wrong_schedule_score':
        schedule['awayTeam']['score'] += 1
    elif corruption == 'conflicting_inactive':
        away['inactives'] = [player(first['personId'], 'Different Name')]
    elif corruption == 'contradictory_played_flag':
        first['played'] = '0'
    else:
        first['played'] = False
    with pytest.raises(ValueError, match=reason):
        validate_final_box(game, DAY, GAME_ID, 'DET', 'NOP', schedule=schedule)


def test_official_final_retries_transport_once_and_abstains_on_unavailable_and_duplicate(monkeypatch):
    valid = complete_box()
    retry = Mock(side_effect=[TimeoutError('transient outage'), {'game': valid}])
    assert load_final_box(DAY, GAME_ID, 'DET', 'NOP', load_page=retry)[0] == valid
    assert retry.call_count == 2
    refused = Mock(side_effect=HTTPError('https://www.nba.com', 403, 'Unavailable', {}, None))
    monkeypatch.setattr('slate_results.games_for_date', lambda _day, **_: [valid])
    assert not collect_final_boxes(DAY, {'DET/NOP'}, load_page=refused)
    assert refused.call_count == 1
    monkeypatch.setattr('slate_results.games_for_date', lambda _day, **_: [valid, valid])
    assert not collect_final_boxes(DAY, {'DET/NOP'}, load_page=refused)
    assert refused.call_count == 1
