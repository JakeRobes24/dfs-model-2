from datetime import date

import pandas as pd
import pytest

from nba_component_projection import COMPONENTS, evaluate_contest, evaluate_history, forecast_components


def observation(day, pid, points=12):
    return {
        'game_date': f'2026-11-{day:02}', 'nba_id': str(pid), 'player': f'Player {pid}',
        'team': 'NYK', 'game': 'NYK@BOS', 'source': 'https://www.nba.com/game/test/box-score',
        'minutes': 24, 'points': points, 'reboundsTotal': 5, 'assists': 4,
        'steals': 1, 'blocks': 1, 'turnovers': 2, 'fieldGoalsAttempted': 10, 'freeThrowsAttempted': 2,
    }


def test_independent_shot_opportunities_move_points_only():
    totals = dict(observation(1, 1), shot_opportunities=10)
    strengths = dict.fromkeys(COMPONENTS, 0)
    forecast = forecast_components(totals, totals, 24, strengths)
    doubled = forecast_components(totals, totals, 24, strengths, shot_opportunities=20)

    assert doubled['points'] == 2 * forecast['points']
    assert {key: doubled[key] for key in COMPONENTS if key != 'points'} == {
        key: forecast[key] for key in COMPONENTS if key != 'points'
    }
    assert forecast_components(totals, totals, 0, strengths) == dict.fromkeys(COMPONENTS, 0)


def test_holdout_outcomes_cannot_select_the_fit_or_feed_same_day_prior():
    history = [observation(day, pid) for day in range(1, 7) for pid in (1, 2)]
    holdout_day = date(2026, 11, 6)
    cutoff = date(2026, 11, 7)
    original = evaluate_history(history, train_before=holdout_day, cutoff=cutoff)
    changed = [dict(row, points=52) if row['game_date'] == holdout_day.isoformat() else row for row in history]
    replay = evaluate_history(changed, train_before=holdout_day, cutoff=cutoff)

    assert original['training_rows'] == original['holdout_rows'] == 2
    assert original['strengths'] == replay['strengths']
    assert replay['fd_errors']['separate']['bias'] == pytest.approx(original['fd_errors']['separate']['bias'] - 40)


def test_contest_uses_only_earlier_stats_and_matches_team_alias():
    history = [observation(day, pid) for day in range(1, 6) for pid in (1, 2)]
    current_day = date(2026, 11, 5)
    contest = pd.DataFrame([{
        'id': '100-1', 'game': 'NY@BOS', 'team': 'NY', 'name': 'Player 1', 'in_game_injury': False,
        'review_minutes': 24, 'daily_fd': 31, 'mid1530': 32, 'actual_component_fd': 33,
    }])
    strengths = dict.fromkeys(COMPONENTS, 100)
    scored = evaluate_contest(history, contest, day=current_day, strengths=strengths)
    before = evaluate_contest(history[:-2], contest, day=current_day, strengths=strengths)

    assert scored == before
    assert scored['all']['n'] == 1
    assert scored['rows'][0]['history_end'] == '2026-11-04'
    assert scored['rows'][0]['separate'] == pytest.approx(28)
