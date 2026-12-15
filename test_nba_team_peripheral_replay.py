from datetime import date

from nba_team_peripheral_replay import forecasts


def history():
    return [dict(source=f'https://www.nba.com/game/aaa-vs-bbb-{game:010d}/box-score',
                 game='AAA@BBB', team=team, nba_id=str(pid + offset),
                 game_date=date(2026, 11, game).isoformat(), minutes=48.,
                 reboundsTotal=4 + pid + game, assists=2 + pid + game)
            for game in range(1, 9) for team, offset in [('AAA',0),('BBB',10)] for pid in range(1,6)]


def test_target_rebounds_and_assists_do_not_feed_target_environment():
    records = history()
    earlier, _ = forecasts(records)
    for row in records:
        if row['game_date'] == '2026-11-07':
            row['assists'] += 2
    after, _ = forecasts(records)
    for first, second in zip(earlier, after):
        if first['day'] == '2026-11-07':
            assert first['actual'] != second['actual']
            assert first['team_volume'] == second['team_volume']
            assert first['personal'] == second['personal']


def test_missing_team_box_blocks_later_exact_history():
    records = [r for r in history() if not (r['game_date']=='2026-11-06' and r['team']=='BBB')]
    rows, coverage = forecasts(records)
    assert rows == []
    assert coverage['verified_games'] == 7
