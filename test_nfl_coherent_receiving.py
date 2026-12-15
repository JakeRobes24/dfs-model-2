import pandas as pd
import pytest

from nfl_coherent_receiving import coherent_receiving, evaluate, _receiving_inputs


def sample(**changes):
    values = {
        'prior_n': 10, 'receptions_prior': .5, 'receiving_yards_prior': 5., 'receiving_tds_prior': .1,
        'receptions_pool': .6, 'receiving_yards_pool': 6., 'receiving_tds_pool': .12,
    }
    return {**values, **changes}


def test_targets_flow_through_catches_to_yards_and_touchdowns():
    rows = pd.DataFrame([sample(), sample(prior_n=0, receptions_prior=0, receiving_yards_prior=0, receiving_tds_prior=0)])
    strengths = dict.fromkeys(('receptions', 'receiving_yards', 'receiving_tds'), 0)
    pred = coherent_receiving(rows, pd.Series([4., 3.]), strengths)

    assert pred.receptions.tolist() == pytest.approx([2., 1.8])
    assert pred.receiving_yards.tolist() == pytest.approx([20., 18.])
    assert pred.receiving_tds.tolist() == pytest.approx([.4, .36])
    assert coherent_receiving(rows, pd.Series([0., 0.]), strengths).eq(0).all().all()


def test_reconciliation_rejects_impossible_historical_conversion():
    rows = pd.DataFrame([sample(), sample(receiving_tds_prior=.6), sample(receiving_tds_pool=.7)])
    assert _receiving_inputs(rows).index.tolist() == [0]


def test_holdout_outcomes_do_not_select_weights():
    rows = []
    for season in (2023, 2024):
        for week in (5, 6):
            rows.append(sample(
                season=season, week=week, game=f'{season}-{week}', id='player', position='WR',
                metric='targets', actual=4., baseline=3., share4=.15, share2=.25, team4=25., opp4=30.,
                receptions_actual=2, receiving_yards_actual=20, receiving_tds_actual=1,
            ))
    frame = pd.DataFrame(rows)
    original = evaluate(frame, train_year=2023, test_year=2024)
    frame.loc[frame.season == 2024, ['actual', 'receptions_actual', 'receiving_yards_actual', 'receiving_tds_actual']] = 0
    modified = evaluate(frame, train_year=2023, test_year=2024)

    for key in ('fit_volume', 'incumbent_strengths', 'coherent_strengths', 'direct_td_brier_strength'):
        assert original[key] == modified[key]
    assert original['holdout']['n'] == modified['holdout']['n'] == 2
    assert original['holdout']['coherent']['subtotal_bias'] == pytest.approx(
        modified['holdout']['coherent']['subtotal_bias'] - 9
    )
