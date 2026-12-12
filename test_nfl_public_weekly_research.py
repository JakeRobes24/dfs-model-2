import pytest
from nfl_public_weekly_research import make_pairs, predicted_rate, evaluate, inspect_pressure, parse_players


def fixture():
    rows=[]
    for year in (2025,2026):
        for week in range(1,11):
            for i in range(30):
                rows.append(dict(year=year,week=week,team='KC',opponent='BUF',
                    id=f'00-{i:07d}',position='RB',carries=10,targets=4,
                    rushing_yards=40,receiving_yards=20))
    return rows


def test_chronological_pairs_and_fit():
    pairs,skip=make_pairs(fixture())
    assert pairs and all(max(r['history_weeks'])<r['week'] for r in pairs)
    result=evaluate(pairs)
    assert all(x['fit']==0 and x['evaluation']['yards_adjusted']==0 for x in result.values())


def test_missing_history_not_zero_filled():
    rows=fixture()
    rows=[r for r in rows if not(r['year']==2025 and r['week']==3 and r['id']=='00-0000000')]
    pairs,skip=make_pairs(rows)
    assert not any(r['year']==2025 and r['week']==5 and r['id']=='00-0000000' for r in pairs)
    assert skip['missing_player_history']>0


def test_rate_uses_prior_only():
    row=dict(prior_n=10,prior_yards=40,position_rate=6,actual_n=100,actual_yards=1000)
    assert predicted_rate(row,10)==5


def test_evaluation_cannot_refit():
    p,_=make_pairs(fixture())
    a=evaluate(p)
    for r in p:
        if r['year']==2026:
            r['actual_yards']=123
    b=evaluate(p)
    assert {k:v['fit'] for k,v in a.items()}=={k:v['fit'] for k,v in b.items()}


def test_pressure_missing_schema_is_explicit():
    result=inspect_pressure(b'season,week\n2025,1\n',2025)
    assert result['status']=='schema_mismatch'


def test_player_schema_fails_closed():
    with pytest.raises(ValueError,match='Missing player schema'):
        parse_players(b'season,week\n2025,1\n',2025)


def test_conflicting_team_opponent():
    rows=fixture()
    rows[0]['opponent']='NYJ'
    with pytest.raises(ValueError,match='Conflicting team opponent'):
        make_pairs(rows)


def test_expired_public_release_redirect_is_reacquired(monkeypatch):
    from hashlib import sha256
    from io import BytesIO
    from urllib.error import HTTPError
    import nfl_public_weekly_research as release

    calls = []
    raw = b'week,targets\n10,6\n'
    def urlopen(request, timeout):
        calls.append(request.full_url)
        if len(calls)==1:
            raise HTTPError(request.full_url, 618, 'jwt:expired', {}, None)
        response=BytesIO(raw)
        response.headers={'Last-Modified':'date'}
        return response
    monkeypatch.setattr(release.urllib.request,'urlopen',urlopen)
    data,details=release.download('player_2026')
    assert len(calls)==2 and calls[1].startswith(calls[0]+'?dfs_refresh=')
    assert data==raw and details['url']==calls[0] and details['sha256']==sha256(raw).hexdigest()


def test_other_public_asset_failures_remain_visible(monkeypatch):
    from urllib.error import HTTPError
    import nfl_public_weekly_research as release

    def urlopen(request, timeout):
        raise HTTPError(request.full_url, 404, 'Not found', {}, None)
    monkeypatch.setattr(release.urllib.request,'urlopen',urlopen)
    with pytest.raises(HTTPError,match='404'):
        release.download('player_2026')


def test_release_missing_blob_response_retries_once(monkeypatch):
    from urllib.error import HTTPError
    from io import BytesIO
    import nfl_public_weekly_research as release
    calls=[]
    def urlopen(request,timeout):
        calls.append(request.full_url)
        if len(calls)==1:
            raise HTTPError(request.full_url,404,'The specified blob does not exist.',{},None)
        response=BytesIO(b'week,targets\n10,6\n')
        response.headers={}
        return response
    monkeypatch.setattr(release.urllib.request,'urlopen',urlopen)
    raw,meta=release.download('player_2026')
    assert len(calls)==2 and calls[1].startswith(calls[0]+'?dfs_refresh=')
    assert meta['url']==calls[0] and raw.startswith(b'week')

def test_repeated_missing_blob_failure_remains_visible(monkeypatch):
    from urllib.error import HTTPError
    import nfl_public_weekly_research as release
    calls=[]
    def urlopen(request,timeout):
        calls.append(request.full_url)
        raise HTTPError(request.full_url,404,'The specified blob does not exist.',{},None)
    monkeypatch.setattr(release.urllib.request,'urlopen',urlopen)
    with pytest.raises(HTTPError,match='404'):
        release.download('player_2026')
    assert len(calls)==2
