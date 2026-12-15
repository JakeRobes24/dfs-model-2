import pytest

from team_rotation_replay import nba_replay, workload_forecast


def test_reserve_and_out_leave_unallocated_capacity():
    games = [({'A': 120, 'B': 60}, 240)] * 4
    counts, remaining = workload_forecast(games, 240, .5, out=['B'], reserve=20)
    assert counts == {'A': 110, 'B': 0}
    assert remaining == 130
    assert sum(counts.values()) + remaining == 240


def test_invalid_budget_inputs_are_rejected():
    with pytest.raises(ValueError, match='denominator'):
        workload_forecast([({'A': 11}, 10)] * 4, 10, .5)
    with pytest.raises(ValueError, match='budget'):
        workload_forecast([({'A': 5}, 10)] * 4, 10, .5, reserve=11)


def test_nba_holdout_does_not_set_rotation_weights_or_reserve():
    def team(day, players):
        return [{'game_date': f'2026-11-{day:02}', 'team': 'NYK', 'game': 'NYK@BOS',
                 'nba_id': str(player), 'minutes': 40.} for player in players]

    early = [row for day in range(1, 6) for row in team(day, range(6))]
    kwargs = {'train_before': '2026-11-06'}
    first = nba_replay(early + team(6, range(6)), **kwargs)
    shifted = nba_replay(early + team(6, range(1, 7)), **kwargs)
    assert first['weight'] == shifted['weight']
    assert first['frozen_other_minutes'] == shifted['frozen_other_minutes']
    assert first['overall']['0.0']['n'] == shifted['overall']['0.0']['n'] == 6
    assert shifted['test_previously_unseen_player_minutes'] == 40
