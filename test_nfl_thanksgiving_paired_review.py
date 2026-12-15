import pytest

from nfl_thanksgiving_paired_review import review


def fixture():
    total = dict(player_id='137123-123', team='KC', position='RB',
                 prior_games="['2026_08_KC_DEN', '2026_09_NYJ_KC', '2026_10_KC_ATL', '2026_11_ARI_KC']",
                 actual=10, daily=6, history=12, reference_4for4='')
    component = dict(total, channel='rushing', actual=4, daily=2,
                     actual_history=3, expected_history=5,
                     observed_volume=8, daily_volume=7, prior_volume=6,
                     route_volume='', route_expected='', blend_route_expected='')
    return total, component


def test_paired_scores_and_game_exclusion():
    total, component = fixture()
    result = review([total], [component])
    assert result['total']['mae'] == {'daily': 4, 'history': 2, 'half_blend': 1}
    assert result['reference'] is None
    assert result['game_sensitivity']['KC@BUF']['excluded_game'] is None
    assert result['game_sensitivity']['PHI@DAL']['excluded_game']['n'] == 1
    assert result['components']['rushing']['overall']['mae']['fixed_expected'] == 1


def test_receiving_fixed_weight_and_missing_route():
    total, component = fixture()
    component.update(channel='receiving', actual=4, actual_history=0, expected_history=4)
    result = review([total], [component])['components']['receiving']
    assert result['overall']['mae']['fixed_expected'] == 1
    assert result['paired_routes'] is None


@pytest.mark.parametrize('problem', ['duplicate', 'nonfinite', 'future', 'team', 'identity', 'negative_volume'])
def test_invalid_paired_inputs(problem):
    total, component = fixture()
    totals = [total]
    if problem == 'duplicate':
        totals.append(dict(total))
    elif problem == 'nonfinite':
        total['daily'] = 'nan'
    elif problem == 'future':
        total['prior_games'] = total['prior_games'].replace('2026_11', '2026_12')
    elif problem == 'team':
        total['team'] = 'DET'
    elif problem == 'identity':
        component['player_id'] = '137123-999'
    elif problem == 'negative_volume':
        component['observed_volume'] = -1
    with pytest.raises(ValueError):
        review(totals, [component])


def test_reference_common_support():
    total, component = fixture()
    other = dict(total, player_id='137123-456', daily=1, reference_4for4=9)
    result = review([total, other], [component])
    assert result['total']['n'] == 2
    assert result['reference']['n'] == 1
    assert result['reference']['mae']['daily'] == 9
    assert result['reference']['mae']['reference_4for4'] == 1
