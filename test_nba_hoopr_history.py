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


def test_rolling_metadata_freezes_current_assets_and_requires_completed_year_pins(monkeypatch):
    import json
    import nba_hoopr_history as capture

    monkeypatch.setenv('DFS_RELEASE_METADATA_TOKEN', 'fixture-token')

    def response(request, timeout):
        assert request.full_url.startswith(capture.RELEASE_API)
        assert request.get_header('Authorization') == 'Bearer fixture-token'
        assert 'Authorization' not in request.headers
        tag=request.full_url.rsplit('/',1)[-1]
        matches=[]
        for i,(name,(kind,size,digest)) in enumerate(ASSETS.items(),start=1):
            if kind!=tag:
                continue
            if name in capture.CURRENT_SEASON:
                size+=1
                digest='a'*64
            matches.append(dict(name=name,size=size,digest='sha256:'+digest,id=i,
                                state='uploaded',updated_at='2026-12-01T00:00:00Z',
                                browser_download_url=capture.ROOT+tag+'/'+name))
        return io.BytesIO(json.dumps(dict(tag_name=tag, assets=matches)).encode())

    monkeypatch.setattr(capture,'urlopen',response)
    frozen=capture.release_manifest()
    assert set(frozen)==set(ASSETS)
    assert {frozen[n]['digest'] for n in capture.CURRENT_SEASON}=={'a'*64}
    assert frozen['player_box_2026.csv']['digest']==ASSETS['player_box_2026.csv'][2]

    def reviewed_completed_asset(request,timeout):
        raw=json.load(response(request,timeout))
        for a in raw['assets']:
            if a['name']=='player_box_2026.csv':
                _, size, digest = capture.REVIEWED_COMPLETED_VARIANTS[a['name']]
                a.update(size=size,digest='sha256:'+digest)
        return io.BytesIO(json.dumps(raw).encode())

    monkeypatch.setattr(capture,'urlopen',reviewed_completed_asset)
    reviewed = capture.release_manifest()['player_box_2026.csv']
    assert (reviewed['size'],reviewed['digest'])==capture.REVIEWED_COMPLETED_VARIANTS['player_box_2026.csv'][1:]
    assert capture.profile_assets('original')['player_box_2026.csv']==ASSETS['player_box_2026.csv']

    def wrong_completed_asset(request,timeout):
        raw=json.load(response(request,timeout))
        for a in raw['assets']:
            if a['name']=='player_box_2026.csv':
                a['digest']='sha256:'+'b'*64
        return io.BytesIO(json.dumps(raw).encode())

    monkeypatch.setattr(capture,'urlopen',wrong_completed_asset)
    with pytest.raises(ValueError,match='Completed-season pin changed'):
        capture.release_manifest()


def test_rolling_download_retries_stale_bytes_but_stays_on_frozen_digest(monkeypatch,tmp_path):
    import nba_hoopr_history as capture
    monkeypatch.setenv('DFS_RELEASE_METADATA_TOKEN', 'fixture-token')
    calls=[]
    def fetch(request,timeout):
        assert request.get_header('Authorization') is None
        calls.append(request.full_url)
        return io.BytesIO(b'older' if len(calls)==1 else b'exact')
    monkeypatch.setattr(capture,'urlopen',fetch)
    name='player_box_2027.csv'
    got=capture.download(name,tmp_path,profile='release',
                         resolved=dict(tag=ASSETS[name][0],size=5,digest=capture.sha(b'exact')))
    assert got['sha256']==capture.sha(b'exact')
    assert len(calls)==2 and calls[1].split('?')[0]==calls[0]


def test_offline_archive_rejects_unpinned_rolling_and_tampered_static(monkeypatch,tmp_path):
    import json
    from zipfile import ZipFile
    import nba_hoopr_history as capture

    name='player_box_2027.csv'
    new=b'hello'
    monkeypatch.setattr(capture,'ASSETS',{name:('tag',len(new),capture.sha(new))})
    source=tmp_path/'archive.zip'
    with ZipFile(source,'w') as z:
        z.writestr(name,new)
        z.writestr('summary.json',json.dumps({'release_profile':'release','errors':{},
                   'provenance':{name:{'bytes':len(new),'sha256':capture.sha(new)}}}))
    fingerprint=capture.sha(source.read_bytes())
    for profile in ('original','release'):
        assert capture.archive_inputs(source,profile,fingerprint)==({name:new},fingerprint)
    with pytest.raises(ValueError,match='independently saved'):
        capture.archive_inputs(source,'release')
    with pytest.raises(ValueError,match='archive fingerprint mismatch'):
        capture.archive_inputs(source,'original','b'*64)
    with ZipFile(source,'w') as z:
        z.writestr(name,b'alter')
    with pytest.raises(ValueError,match='member fingerprint mismatch'):
        capture.archive_inputs(source,'original')
