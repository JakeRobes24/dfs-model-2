from datetime import date, timedelta
from unittest.mock import patch

from nba_final_box_cache import FinalBoxCache
from slate_research import recent_boxscores
from test_slate_results import complete_box


def test_cache_is_bounded_expiring_and_isolates_mutation():
    day = date(2026, 11, 24)
    clock = [0.]
    cache = FinalBoxCache(max_entries=1, ttl_seconds=10, clock=lambda: clock[0])
    key = (day, '0022600001', 'BOS', 'NYK')
    rows = [dict(team=team, game='BOS@NYK', game_date=day, minutes=30) for team in ('BOS','NYK')]
    cache.put(key, rows[:1])
    assert cache.get(key) is None
    cache.put(key, rows)
    rows[0]['minutes'] = 99
    assert cache.get(key)[0]['minutes'] == 30
    cached = cache.get(key)
    cached[0]['minutes'] = 0
    assert cache.get(key)[0]['minutes'] == 30
    assert cache.get((day, '0022600001', 'NYK', 'BOS')) is None
    clock[0] = 10.
    assert cache.get(key) is None
    cache.put(key, rows)
    key2 = (day, '0022600002', 'BOS','NYK')
    cache.put(key2, rows)
    assert cache.get(key) is None and cache.get(key2) is not None


def test_recent_rotation_windows_reuse_only_successful_matching_final_boxes():
    slate = date(2026,11,25)
    day = slate-timedelta(days=1)
    item = dict(awayTeam={'teamTricode':'BOS'}, homeTeam={'teamTricode':'NYK'},
                gameId='0022600001', gameStatus=3)
    full = complete_box(day=day, game_id=item['gameId'], away='BOS', home='NYK')
    partial = dict(full, awayTeam=dict(full['awayTeam'], players=full['awayTeam']['players'][:-1]))
    cache = FinalBoxCache()
    with patch('slate_research.games_for_date', return_value=[item]) as schedule, \
         patch('slate_research.nba_page', side_effect=[{'game': partial}, {'game': full}]) as box:
        first, status = recent_boxscores(slate, {'BOS@NYK'},days_back=1,box_cache=cache)
        assert not first and '0/1 final' in status
        second, status = recent_boxscores(slate, {'BOS@NYK'},days_back=1,box_cache=cache)
        assert len(second) == 12 and '0 recently' in status
        third, status = recent_boxscores(slate, {'BOS@NYK'},days_back=1,box_cache=cache)
        assert third == second and '1 recently' in status
        assert schedule.call_count == 3 and box.call_count == 2


def test_ranked_history_refuses_to_bridge_unknown_calendar_date():
    slate = date(2026,12,2)
    first = slate-timedelta(days=1)
    last = slate-timedelta(days=3)

    def schedule(day):
        if day not in (first,last):
            raise TimeoutError('calendar missing')
        return [dict(awayTeam={'teamTricode':'BOS'},homeTeam={'teamTricode':'NYK'},
                     gameId=f'00226000{day.day:02}',gameStatus=3)]

    def box(url):
        gid = url.split('/')[-2].rsplit('-', 1)[-1]
        day = first if gid.endswith('01') else last
        return {'game': complete_box(day=day, game_id=gid, away='BOS', home='NYK')}

    def rows(game,url):
        return [dict(team='BOS',game_date=first if game['gameId'].endswith('01') else last)]

    with patch('slate_research.games_for_date',side_effect=schedule), \
         patch('slate_research.nba_page',side_effect=box), \
         patch('slate_research.read_box',side_effect=rows):
        result,_ = recent_boxscores(slate,{'BOS@NYK'},days_back=3,include_schedule_ranks=True)
    assert {r['game_date']:r['prior_team_game_rank'] for r in result} == {first:1,last:None}


def test_regular_schedule_rank_requires_matching_box_and_preserves_other_rank():
    slate = date(2026, 12, 4)
    schedule = {
        slate - timedelta(days=rank): [dict(
            awayTeam={'teamTricode': 'BOS'}, homeTeam={'teamTricode': 'NYK'},
            gameId=f'{prefix}260000{rank}', gameStatus=3,
        )] for rank, prefix in enumerate(('002', '006', '002'), 1)
    }

    def rows(game, _url):
        game_id = game['gameId']
        day = slate - timedelta(days=int(game_id[-1]))
        return [dict(team='BOS', game_id=game_id, game_date=day, game='BOS@NYK'),
                dict(team='NYK', game_id=game_id, game_date=day, game='NYK@CHI')]

    def box(url):
        gid = url.split('/')[-2][-10:]
        day = slate - timedelta(days=int(gid[-1]))
        return {'game': complete_box(day=day, game_id=gid, away='BOS', home='NYK')}

    with patch('slate_research.games_for_date', side_effect=schedule.__getitem__), \
         patch('slate_research.nba_page', side_effect=box), \
         patch('slate_research.read_box', side_effect=rows):
        result, _ = recent_boxscores(slate, {'BOS@NYK'}, days_back=3, include_schedule_ranks=True)
    ranks = {r['game_id']: (r['prior_team_game_rank'], r['prior_team_regular_game_rank'])
             for r in result if r['team'] == 'BOS'}
    assert ranks == {'0022600001': (1, 1), '0062600002': (2, None), '0022600003': (3, 2)}
    assert all(r['prior_team_regular_game_rank'] is None for r in result if r['team'] == 'NYK')
