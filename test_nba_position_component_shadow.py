from datetime import date, timedelta
import json

import pandas as pd
import pytest

from nba_season_component_capture import attach_position_component_shadow


SLATE = date(2026, 12, 2)
AS_OF = '2026-12-02T22:00:00Z'
TIP = '2026-12-03T00:00:00Z'
PLAYER = '137472-2345'


def component_inputs():
    pool = pd.DataFrame([
        dict(fanduel_id=PLAYER, fanduel_name='Example Forward', team='BOS', game='BOS@NYK',
             eligible=True, adjusted_minutes=28, projected_fd_points=31., adjusted_fd_points=33.),
        dict(fanduel_id='137472-3456', fanduel_name='Unsupported Center', team='NYK', game='BOS@NYK',
             eligible=True, adjusted_minutes=16, projected_fd_points=18., adjusted_fd_points=18.),
    ])
    boxes = []
    for rank in range(1, 7):
        game_id = f'00226000{rank:02}'
        boxes.append(dict(player='Example Forward', team='BOS', game='CHI@BOS',
                          game_date=SLATE - timedelta(days=rank * 2), nba_id='234', game_id=game_id,
                          prior_team_game_rank=rank, source=f'https://www.nba.com/game/chi-vs-bos-{game_id}/box-score',
                          published_at=None, effective_at='2026-12-01T22:00:00Z',
                          effective_basis='verified_final_observation', retrieved_at=AS_OF,
                          position='F', minutes=26, points=15, reboundsTotal=6, assists=5,
                          steals=1, blocks=1, turnovers=2, fieldGoalsAttempted=12, freeThrowsAttempted=4))
    workload = dict(fanduel_id=PLAYER, minutes=28, minutes_basis='conditional_on_playing',
                    scenario='standard', source='Reviewed workload',
                    published_at='2026-12-02T21:55:00Z', retrieved_at=AS_OF)
    probability = dict(fanduel_id=PLAYER, p_play=.75, p_play_basis='unconditional_play_probability',
                       scenario='standard', source='Verified availability estimate',
                       published_at='2026-12-02T21:58:00Z', retrieved_at=AS_OF)
    return pool, boxes, workload, probability


def attach(pool, boxes, workload, **kwargs):
    options = dict(slate=SLATE, as_of=AS_OF, tips={'BOS@NYK': TIP}, workload=workload)
    return attach_position_component_shadow(pool, boxes, **(options | kwargs))


def test_archived_components_pass_through_review_without_touching_incumbents():
    pool, boxes, workload, probability = component_inputs()
    output = attach(pool, boxes, [workload], availability=[probability])
    pd.testing.assert_frame_equal(output[pool.columns], pool)
    assert list(output.fanduel_id) == [PLAYER, '137472-3456']
    row = output.iloc[0]
    expected = dict(points=16.253235408857215, rebounds=6.153543462007633, assists=4.920240212337348,
                    steals=.961118682993314, blocks=.9962033655622028, turnovers=1.8951409668793275,
                    opp=14.317128114515937)
    assert json.loads(row.shadow_component_components_json) == pytest.approx(expected, abs=1e-13)
    assert row.shadow_component_conditional_fd == pytest.approx(34.99467306055962, abs=1e-13)
    assert row.shadow_component_unconditional_fd == pytest.approx(.75 * row.shadow_component_conditional_fd)
    assert pd.isna(output.iloc[1].shadow_component_conditional_fd)
    assert len(json.loads(row.shadow_component_inputs_json)['history']) == 6

    # The workload comparison isolates minutes while the common-minute
    # comparison above isolates rates. Target outcomes are ignored by both.
    revised = pool.assign(adjusted_minutes=[30, 16], actual_minutes=[7, 31], actual_points=[100, 2])
    row2 = attach(revised, boxes, [dict(workload, minutes=30)]).iloc[0]
    assert row2.shadow_component_rate_fd == pytest.approx(row.shadow_component_rate_fd)
    assert row2.shadow_component_conditional_fd == pytest.approx(row.shadow_component_conditional_fd * 30 / 28)
    assert pd.isna(row2.shadow_component_unconditional_fd)


@pytest.mark.parametrize('change', [
    {'team': 'NYK'},
    {'game_date': SLATE},
    {'game_id': '0012600001'},
    {'effective_at': '2026-12-02T22:01:00Z'},
    {'published_at': '2026-12-02T21:30:00'},
    {'fieldGoalsAttempted': None},
    {'minutes': 4},
    {'nba_id': '987'},
])
def test_wrong_team_target_game_incomplete_or_improper_history_abstains(change):
    pool, boxes, workload, probability = component_inputs()
    boxes[0].update(change)
    row = attach(pool, boxes, [workload], availability=[probability]).iloc[0]
    assert row.shadow_component_p_play == .75
    assert pd.isna(row.shadow_component_conditional_fd)
    assert pd.isna(row.shadow_component_unconditional_fd)


def test_ambiguous_windows_duplicate_workload_and_unverified_cutoffs_abstain():
    pool, boxes, workload, _ = component_inputs()
    conflict = pd.concat([pool, pool.iloc[[0]].assign(fanduel_id='137472-4567')], ignore_index=True)
    for output in (attach(conflict, boxes, [workload, dict(workload, fanduel_id='137472-4567')]),
                   attach(pool, [*boxes, boxes[0]], [workload]),
                   attach(pool, boxes, [workload, workload]),
                   attach(pool, boxes, [dict(workload, minutes_basis='unconditional')]),
                   attach(pool, boxes, [dict(workload, published_at='2026-12-02T14:00:00Z')]),
                   attach(pool, boxes, [workload], as_of=TIP),
                   attach(pool, boxes, [workload], tips={})):
        assert output.shadow_component_conditional_fd.isna().all()


def test_no_default_questionable_forecast_and_position_fallback_matches_archive():
    pool, boxes, workload, _ = component_inputs()
    boxes[0]['position'] = ''
    pool['prelock_status'] = ['questionable', '']
    assert attach(pool, boxes, [workload]).shadow_component_conditional_fd.isna().all()
    row = attach(pool, boxes, [dict(workload, scenario='questionable_active')], scenario='questionable_active').iloc[0]
    assert row.shadow_component_conditional_fd == pytest.approx(35.14925117980455, abs=1e-13)
    assert json.loads(row.shadow_component_inputs_json)['reference_position'] == 'ALL'
    for hold in ('out', 'doubtful'):
        output = attach(pool.assign(prelock_status=hold), boxes,
                        [dict(workload, scenario='questionable_active')], scenario='questionable_active')
        assert output.shadow_component_conditional_fd.isna().all()
