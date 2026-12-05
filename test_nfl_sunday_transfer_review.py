import pytest
from nfl_sunday_transfer_review import METRICS, transfer_review, touchdown_review


def workload(season, actual, games=24):
    return [dict(player_id=str(i), team='KC', position='RB', signal_game=f'{season}_01_KC_LA',
                 game=f'{season}_02_KC_{chr(65+i//26)}{chr(65+i%26)}', week='2', metric=metric,
                 actual=actual, last_game=20, four_game=10)
            for i in range(games) for metric in METRICS]


def test_fit_uses_only_training():
    result = transfer_review(workload(2025, 15), workload(2026, 10))
    for metric in METRICS:
        assert result[metric]['weight'] == .5
        assert result[metric]['test_baseline'] == 0
        assert result[metric]['test_frozen'] == 5


def test_ties_prefer_baseline():
    result = transfer_review(workload(2025, 11.25), workload(2026, 20))
    assert result['targets']['weight'] == 0


@pytest.mark.parametrize('problem', ['duplicate', 'future', 'nan', 'team', 'small'])
def test_reject_invalid_workload(problem):
    rows = workload(2025, 10)
    if problem == 'duplicate':
        rows.append(rows[0].copy())
    elif problem == 'future':
        rows[0]['signal_game'] = rows[0]['game']
    elif problem == 'nan':
        rows[0]['actual'] = 'nan'
    elif problem == 'team':
        rows[0]['team'] = 'BUF'
    elif problem == 'small':
        rows = workload(2025, 10, games=5)
    with pytest.raises(ValueError):
        transfer_review(rows, workload(2026, 10))


def td():
    return dict(game_id='2026_05_KC_LA', team='KC', gsis_id='x', week='5', position='RB',
                event=1, event_forecast=.5, flat_rate_forecast=.7, zone_rate_forecast=.8)


def test_paired_brier():
    row = td()
    result = touchdown_review([row, dict(row, gsis_id='y', event=0)])
    assert result['overall']['event_rate'] == .5
    assert result['overall']['brier']['event_forecast'] == .25
    assert result['overall']['brier']['flat_rate_forecast'] == pytest.approx(.29)


@pytest.mark.parametrize('field,value', [('event', .5), ('zone_rate_forecast', 1.1), ('week', 6), ('team', 'BUF')])
def test_invalid_td(field, value):
    row = td()
    row[field] = value
    with pytest.raises(ValueError):
        touchdown_review([row])


def test_duplicate_td():
    with pytest.raises(ValueError):
        touchdown_review([td(), td()])
