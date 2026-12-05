from datetime import date
from hashlib import sha256
import json

import pandas as pd
import pytest

from nba_position_component_grade import aggregate_component_grades, grade_component_shadow
from nba_scoring_inputs import capture_scoring_inputs
from nba_season_component_capture import POSITION_VERSION
from slate_execution import CONFIG_BYTES
from slate_import import reconcile_exports
from test_nba_csv_pipeline_integration import synthetic_exports


def fixture(day='2026-12-02'):
    contest, daily = synthetic_exports()
    pool, contest_id, _ = reconcile_exports(contest, daily)
    captured = day + 'T23:00:00+00:00'
    tip = day + 'T23:45:00+00:00'
    model = 'c' * 40
    inputs = capture_scoring_inputs(contest, daily, date.fromisoformat(day), captured,
                                    pd.DataFrame(), [], [], model_revision=model)
    payload = dict(
        version=1, slate_date=day, contest_id=str(contest_id), model_revision=model,
        captured_at=captured, scoring_as_of=captured, scenario='standard',
        contest_sha256=sha256(contest).hexdigest(), daily_sha256=sha256(daily).hexdigest(),
        policy_sha256=sha256(CONFIG_BYTES).hexdigest(), tips=dict.fromkeys(pool.game.unique(), tip),
        scoring_inputs_json=inputs.decode(), scoring_inputs_sha256=sha256(inputs).hexdigest(),
        forecasts=[],
    )
    for i, row in enumerate(pool.itertuples()):
        shadow = dict(version=POSITION_VERSION, scenario='standard', captured_at=captured, tip=tip,
                      minutes=None, minutes_basis=None, conditional_fd=None, support='No verified history')
        if i < 3:
            probability = 0.8
            evidence = dict(p_play=probability, scenario='standard', p_play_basis='unconditional_play_probability',
                            source='Observed availability estimate', published_at=captured, retrieved_at=captured)
            shadow.update(minutes=30, minutes_basis='conditional_on_playing',
                          p_play=probability, inputs_json=json.dumps(dict(availability=evidence)))
        if i == 0:
            shadow.update(conditional_fd=26, rate_fd=26 / 30, unconditional_fd=20.8, support='supported',
                          components_json=json.dumps(dict(points=20, rebounds=5, assists=0, steals=0,
                                                          blocks=0, turnovers=0)))
        payload['forecasts'].append(dict(
            fanduel_id=row.fanduel_id, team=row.team, game=row.game, eligible=True,
            solver_decision='daily_salary_review' if i == 0 else 'selectable',
            prelock_starter='starter' if i == 0 else '',
            daily_points=row.projected_fd_points, daily_minutes=row.projected_minutes,
            reviewed_points=31, reviewed_minutes=30, **{'shadow_component_' + k: v for k, v in shadow.items()},
        ))
    results = pool.iloc[:4][['fanduel_id', 'team', 'game']].assign(
        outcome=['Played', 'Did not play', 'Played', 'Played'],
        nba_source=['Official final box', 'Official final box', 'Official final box', None],
        actual_comparison=['Agrees', '', 'Differs', ''],
        nba_fd_points=[27, None, 10, 15], nba_actual_minutes=[31, None, 15, 20],
        nba_points=[21, None, 10, 15], nba_reboundsTotal=[5, None, 0, 0],
        slate_date=date.fromisoformat(day),
    )
    return payload, contest, daily, results


def grade(fixture_value):
    payload, contest, daily, results = fixture_value
    return grade_component_shadow(json.dumps(payload).encode(), contest, daily, results)


def test_paired_grading_preserves_unsupported_and_unresolved_slots():
    report = grade(fixture())
    assert report['coverage'] == dict(pool=36, played=1, dnp=1, unresolved=34, shadow_supported=1,
                                      eligible=36, selectable=35)
    assert report['fd']['selectable_played'] == {}
    assert report['players'][0]['solver_decision'] == 'daily_salary_review'
    assert report['players'][0]['starter'] == 'starter'
    assert [r['n'] for r in report['fd']['all_played'].values()] == [1, 1, 1]
    assert report['fd']['all_played']['shadow_component_conditional_fd']['mae'] == 1
    assert report['fd']['all_played']['reviewed_points']['mae'] == 4
    assert report['fd']['all_played']['daily_points']['mae'] == 23
    assert report['minutes']['shadow_component_minutes']['mae'] == 1
    assert report['components']['points']['mae'] == 1
    assert report['component_rates']['rebounds']['mae'] == pytest.approx(5 / 30 - 5 / 31)
    assert report['availability'] == {'n': 2, 'brier': pytest.approx(.34)}
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize('change,match', [
    ('embedded', 'recorded comparators'),
    ('timeline', 'same frozen review'),
    ('workload', 'same conditional workload'),
    ('unconditional', 'probability once'),
    ('identity', 'conflicting identity'),
    ('outcome_date', 'different contest or date'),
])
def test_invalid_frozen_comparators_and_wrong_outcomes_fail_closed(change, match):
    values = fixture()
    payload, _, _, results = values
    forecast = payload['forecasts'][0]
    if change == 'embedded':
        payload['scoring_inputs_json'] += ' '
    elif change == 'timeline':
        forecast['shadow_component_captured_at'] = '2026-12-02T23:01:00+00:00'
    elif change == 'workload':
        forecast['shadow_component_minutes'] = 29
    elif change == 'unconditional':
        forecast['shadow_component_unconditional_fd'] *= .8
    elif change == 'identity':
        forecast['team'] = 'NYK'
    elif change == 'outcome_date':
        results['slate_date'] = '2026-12-01'
    with pytest.raises(ValueError, match=match):
        grade(values)


def test_date_block_aggregation_uses_one_receipt_per_day():
    first = grade(fixture())
    second = grade(fixture('2026-12-03'))
    paired, = aggregate_component_grades([first, second])
    cohort = paired['comparison']['all_played']
    assert cohort['dates'] == cohort['players'] == 2
    assert cohort['mae_delta_shadow_minus_baseline']['daily_points'] == {
        'mean': -22, 'date_block_interval95': [-22, -22],
    }
    with pytest.raises(ValueError, match='one component capture per date'):
        aggregate_component_grades([first, first])
