import csv,io
import pytest
from nba_hoopr_history import build,score,ASSETS,SCORE


def dump(rows):
    s=io.StringIO();w=csv.DictWriter(s,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows);return s.getvalue().encode()


def sample():
    schedule=[];box=[]
    for i in range(1,9):
        day=f'2026-11-{i:02d}'
        schedule.append(dict(game_id=str(i),season='2027',season_type='2',game_date=day,
            away_id='1',home_id='2',away_score=50,home_score=50,status_period=4,status_type_completed='true'))
        for t,o in [('1','2'),('2','1')]:
            for j in range(5):
                box.append(dict(game_id=str(i),season='2027',season_type='2',game_date=day,
                    team_id=t,opponent_team_id=o,athlete_id=str(int(t)*100+j),
                    minutes=48,did_not_play='false',starter='true',
                    **{k:10 if k=='points' else 0 for k in SCORE}))
    return schedule,box


def test_complete_schedule_and_played_windows():
    s,b=sample();r,c=build(dump(s),dump(b),2027)
    assert c['verified_games']==8 and c['played_rows']==80 and len(r)==20
    assert score(r,0,0)['fd_mae']==0
    assert all(max(x['prior_days'])<x['day'] for x in r)


def test_bad_game_blocks_consecutive_window():
    s,b=sample();b=[x for x in b if x['game_id']!='3']
    r,c=build(dump(s),dump(b),2027)
    assert c['verified_games']==7 and c['excluded']['unverified_final_games']==1
    assert not r and c['excluded']['blocked_prior_team_window']==4


def test_target_result_does_not_change_its_predictors():
    s,b=sample();a,_=build(dump(s),dump(b),2027)
    for x in b:
        if x['game_id']=='7' and x['team_id']=='1':x['assists']=5
    z,_=build(dump(s),dump(b),2027)
    first=next(x for x in a if x['game']=='7' and x['team']=='1')
    other=next(x for x in z if x['game']=='7' and x['id']==first['id'])
    assert first['rate6']==other['rate6'] and first['m6']==other['m6']
    assert first['actual_fd']!=other['actual_fd']


def test_duplicate_and_pinned_assets():
    s,b=sample();s.append(s[0])
    with pytest.raises(ValueError,match='Duplicate'):build(dump(s),dump(b),2027)
    assert len(ASSETS)==4 and all(len(v[2])==64 for v in ASSETS.values())


@pytest.mark.parametrize('same_bytes', [True, False])
def test_expired_signed_redirect_retries_without_relaxing_pin(monkeypatch, tmp_path, same_bytes):
    from urllib.error import HTTPError

    import nba_hoopr_history as capture

    name = 'player_box_2027.csv'
    sample = b'exact'
    monkeypatch.setitem(ASSETS, name, ('tag', len(sample), capture.sha(sample)))
    calls = []

    def fetch(request, timeout):
        calls.append(request.full_url)
        if len(calls) == 1:
            raise HTTPError(request.full_url, 618, 'jwt:expired', {}, None)
        return io.BytesIO(sample if same_bytes else b'other')

    monkeypatch.setattr(capture, 'urlopen', fetch)
    if same_bytes:
        assert capture.download(name, tmp_path)['sha256'] == capture.sha(sample)
        assert (tmp_path/name).read_bytes() == sample
    else:
        with pytest.raises(ValueError, match='changed or incomplete'):
            capture.download(name, tmp_path)
        assert not (tmp_path/name).exists()
    assert len(calls) == 2 and calls[1].split('?')[0] == calls[0]


def test_capture_profile_diff_is_explicit_and_does_not_modify_original():
    from nba_hoopr_history import PROFILE_DELTAS

    assert set(PROFILE_DELTAS['nov30-2010z'])=={'player_box_2027.csv'}
    assert PROFILE_DELTAS['nov30-2010z']['player_box_2027.csv'][2]!=ASSETS['player_box_2027.csv'][2]
