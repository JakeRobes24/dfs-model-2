from datetime import date

import pytest

from nba_component_projection import COMPONENTS
from nba_role_component_replay import evaluate_role_history, project_role_components
from test_nba_component_projection import observation


def test_role_weights_only_use_pregame_minutes():
    history = [
        dict(observation(1, 1), minutes=12, assists=1),
        dict(observation(2, 1), minutes=20, assists=2),
        dict(observation(3, 1), minutes=35, assists=11),
        dict(observation(4, 1), minutes=35, assists=11),
    ]
    peers = dict(history[0], shot_opportunities=12)
    strengths = dict.fromkeys(COMPONENTS, 0)
    simple_low = project_role_components(history, peers, 12, strengths)
    role_low = project_role_components(history, peers, 12, strengths, bandwidth=4)
    simple_high = project_role_components(history, peers, 35, strengths)
    role_high = project_role_components(history, peers, 35, strengths, bandwidth=4)
    assert role_low['assists'] < simple_low['assists']
    assert role_high['assists'] > simple_high['assists']


def test_held_out_fixture_cannot_set_bandwidth():
    records = [observation(day, pid) for day in range(1, 7) for pid in (1, 2)]
    train_before, cutoff = date(2026, 11, 6), date(2026, 11, 7)
    first = evaluate_role_history(records, train_before=train_before, cutoff=cutoff)
    for record in records:
        if record['game_date'] == '2026-11-06':
            record['points'] += 5
    changed = evaluate_role_history(records, train_before=train_before, cutoff=cutoff)
    assert first['chosen_bandwidth'] is None and changed['chosen_bandwidth'] is None
    assert first['strengths'] == changed['strengths']
    assert changed['selected']['fd_mae'] == pytest.approx(first['selected']['fd_mae'] + 5)
