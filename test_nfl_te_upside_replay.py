from types import SimpleNamespace

from nfl_te_upside_replay import make_rows


def sample():
    games = {(2026,'CAR',w):(f'game{w}','TB') for w in range(1,6)}
    boxes = {(f'game{w}','CAR','a'):SimpleNamespace(season=2026,week=w,position='TE',
             offense_snaps=20,targets=3,receptions=1,receiving_yards=10,receiving_tds=0)
             for w in range(1,6)}
    return games,boxes


def test_low_volume_cohort_uses_prior_targets_and_strict_four_game_history():
    games, boxes = sample()
    before, = make_rows(games, boxes)
    boxes['game5','CAR','a'].targets = 10
    boxes['game5','CAR','a'].receiving_tds = 1
    after, = make_rows(games, boxes)
    assert after['past_events'] == before['past_events']
    assert after['previous_average_targets'] == before['previous_average_targets'] == 3
    assert after['prior_games'] == ['game1','game2','game3','game4']
    assert all(after['actual'].values()) and not any(before['actual'].values())
    del boxes['game3','CAR','a']
    assert list(make_rows(games,boxes)) == []


def test_missing_outcome_cannot_be_a_negative_tail_event():
    games, boxes = sample()
    boxes['game5','CAR','a'].receiving_yards = float('nan')
    assert list(make_rows(games,boxes)) == []
