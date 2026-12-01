import pytest
from nfl_high_value_opportunity import pairs,forecast,evaluate,metrics


def fixture():
    rows=[];calendar={}
    for year in (2025,2026):
        calendar[year,'KC']={w:(f'{year}-{w}','BUF') for w in range(1,9)}
        for w in range(1,9):
            for i in range(30):
                rows.append(dict(year=year,week=w,team='KC',game=f'{year}-{w}',id=str(i),
                    channel='targets',position='WR',opportunities=10,red_zone=2,inside5=1))
    return rows,calendar

def test_chronology_and_baseline():
    r,c=fixture();data,_,coverage=pairs(r,c)
    assert data and all(max(x['history_weeks'])<x['week'] for x in data)
    assert all(forecast(x,0)==x['prior_count']/4 for x in data)
    assert all(x['position_rate']==(.2 if x['metric']=='red_zone' else .1) for x in data)
    assert sum(x['evaluated_rows'] for x in coverage)==len(data)/2

def test_current_week_actuals_do_not_change_forecast():
    r,c=fixture();before,_,_=pairs(r,c)
    for x in r:
        if x['year']==2026 and x['week']==8:
            x['opportunities']=30;x['red_zone']=10;x['inside5']=5
    after,_,_=pairs(r,c)
    assert [forecast(x,20) for x in before]==[forecast(x,20) for x in after]

def test_missing_prior_positive_opportunity_is_not_zero():
    r,c=fixture();r=[x for x in r if not(x['year']==2026 and x['id']=='0' and x['week']==4)]
    data,excluded,_=pairs(r,c)
    assert excluded['missing_consecutive_positive_history']>0
    assert not any(x['year']==2026 and x['id']=='0' and x['week']==8 for x in data)

def test_fit_not_changed_by_holdout():
    r,c=fixture();data,_,_=pairs(r,c);a=evaluate(data)
    for x in data:
        if x['year']==2026:x['actual']=10
    b=evaluate(data)
    assert a['targets_red_zone']['weight']==b['targets_red_zone']['weight']==0
    assert a['carries_inside5']['status']=='insufficient_support'

def test_reject_invalid_counts_and_duplicate_rows():
    r,c=fixture()
    with pytest.raises(ValueError,match='Duplicate'):
        pairs(r+[r[0]],c)
    r[0]['inside5']=3
    with pytest.raises(ValueError,match='Invalid'):
        pairs(r,c)
