from datetime import date

import pandas as pd
import pytest

from nba_component_projection import COMPONENTS, evaluate_contest
from nba_shot_opportunity_shadow import verified_shot_forecasts
from test_nba_component_projection import observation


def test_shots_use_exact_game_and_unchanged_daily_baseline():
    review = pd.DataFrame([
        dict(id='100-1', team='NY', game='BOS@NY', minutes=20., daily_fd=16., review_minutes=30.),
        dict(id='100-2', team='NY', game='BOS@NY', minutes=20., daily_fd=18., review_minutes=30.),
    ])
    projected = pd.DataFrame([
        dict(fanduel_id=f'100-{i}', team='NYK', game='BOS@NYK', projected_minutes=20.,
             projected_fd_points=16., daily_box_fieldGoalsAttempted=10., daily_box_freeThrowsAttempted=5.,
             identity_match='exact')
        for i in (1, 2)
    ])
    forecasts, coverage = verified_shot_forecasts(review, projected)
    assert forecasts == {'100-1': pytest.approx(18.3)}
    assert coverage == {'archived_rows': 2, 'verified_original_shot_rows': 1}


def test_contest_shot_anchor_moves_only_projected_points():
    history = [observation(day, pid) for day in range(1, 5) for pid in (1, 2)]
    review = pd.DataFrame([dict(
        id='100-1', name='Player 1', team='NYK', game='NYK@BOS', minutes=24., daily_fd=28.,
        review_minutes=24., mid1530=28., actual_component_fd=28., in_game_injury=False,
    )])
    common = dict(day=date(2026, 11, 5), strengths=dict.fromkeys(COMPONENTS, 0))
    base = evaluate_contest(history, review, **common)
    weighted = evaluate_contest(history, review, **common,
                                shot_anchors={'100-1': 21.76}, shot_anchor_weight=.5)
    assert weighted['rows'][0]['separate'] - base['rows'][0]['separate'] == pytest.approx(6.)
