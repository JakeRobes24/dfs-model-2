import pytest
from nfl_game_environment import review_game_environment


def fixture():
    a = dict(contest_id='1', contest_sha256='a', daily_sha256='b',
             players=[{'game':'TEN@JAX'}, {'game':'NO@CIN'}])
    r = dict(game='TEN@JAX', kickoff='2026-11-29T18:00:00Z',
             published_at='2026-11-28T16:19:00Z', observed_at='2026-11-29T15:30:00Z',
             quoted_at=None, source='Example', book='book', source_url='https://example.com',
             total=48.5, home_spread=-13.5)
    p = {k:a[k] for k in ('contest_id','contest_sha256','daily_sha256')}
    p.update(slate_date='2026-11-29', rows=[r])
    return a,p


def run(a,p):
    return review_game_environment(a,p,slate_date='2026-11-29',cutoff_utc='2026-11-29T16:00:00Z')


def test_article_context_is_not_timed_quote():
    a,p=fixture()
    result=run(a,p)
    row=result['games'][1]
    assert row['references'][0]['implied_home']==31
    assert row['references'][0]['implied_away']==17.5
    assert row['timed_quote_count']==0 and row['timed_implied_home'] is None
    assert result['games'][0]['reference_count']==0
    assert not result['certified']


def test_timed_quote_kept_and_article_cannot_supersede():
    a,p=fixture()
    r=p['rows'][0]
    p['rows'].append(dict(r,quoted_at='2026-11-29T15:00:00Z',total=46.5))
    out=run(a,p)['games'][1]
    assert out['timed_quote_count']==1 and out['timed_implied_home']==30


@pytest.mark.parametrize('field,value',[('game','JAX@TEN'),('quoted_at','2026-11-29T13:00:00Z'),
    ('quoted_at','2026-11-29T17:00:00Z'),('total',float('nan')),('home_spread',-100),
    ('kickoff','2026-11-30T18:00:00Z'),('published_at','2026-11-27T16:19:00Z')])
def test_invalid_record(field,value):
    a,p=fixture()
    p['rows'][0][field]=value
    result=run(a,p)
    assert result['games'][1]['reference_count']==0 and result['rejected']


def test_conflict_and_scope():
    a,p=fixture()
    p['rows'].append(dict(p['rows'][0],total=47))
    assert run(a,p)['games'][1]['reference_count']==0
    p['daily_sha256']='wrong'
    with pytest.raises(ValueError):
        run(a,p)
