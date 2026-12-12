from nfl_opponent_rate_shadow import evaluate


def rows():
    return [dict(season=y,week=5,game=f'{y}_{i}',player=str(i),position='QB',actual_yards=110,actual_rate=5.5,volume=20,raw_rate=5,base_rate=5,opponent_delta=1) for y in (2025,2026) for i in range(10)]


def test_fit_uses_only_earlier_season():
    x=rows();a=evaluate(x)['QB'];assert a['weight']==.5
    for r in x:
        if r['season']==2026:r['actual_yards']=10
    b=evaluate(x)['QB'];assert b['weight']==a['weight'];assert b['test']['adjusted']['yard_mae']>b['test']['pooled']['yard_mae']


def test_equal_candidate_support():
    a=evaluate(rows())['QB']['test'];assert a['raw']['n']==a['pooled']['n']==a['adjusted']['n']==10
