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


def test_supported_zero_needs_explicit_count_and_other_positive_opportunity():
    from nfl_high_value_opportunity import zero_channel_rows,counting_coverage
    s=dict(year=2026,week=1,position='RB',opp='BUF',carries=3,targets=0,attempts=0,sacks_suffered=0)
    stats={('g','KC','p'):s,('g','KC','q'):dict(s,carries=0),
           ('g','KC','r'):dict(s,targets=None),('g','KC','x'):s}
    zeros=zero_channel_rows({('g','KC','x'):{'targets':1}},stats)
    assert len(zeros)==1 and zeros[0]['id']=='p' and zeros[0]['channel']=='targets'
    coverage=counting_coverage(stats,[],zeros)
    target=next(r for r in coverage if r['channel']=='targets')
    assert target['weekly_rows']==4 and target['unknown_count']==1
    assert target['explicit_zero_count']==3 and target['supported_zero']==1

def test_expanded_cohort_accepts_proven_zero_history_and_outcome_only():
    r,c=fixture()
    for x in r:
        if x['id']=='0' and x['week'] in (4,8):
            x.update(opportunities=0,red_zone=0,inside5=0,explicit_zero_with_other_opportunity=True)
    with pytest.raises(ValueError,match='Invalid'):
        pairs(r,c)
    rows,_,coverage=pairs(r,c,include_explicit_zero=True)
    target=next(x for x in rows if x['year']==2026 and x['id']=='0' and x['week']==8 and x['metric']=='red_zone')
    assert target['prior_n']==30 and target['actual']==0 and forecast(target,0)==1.5
    assert 'supported_rows' in coverage[0]
    assert metrics([target],0)['conditional_actual_volume_mae']==0
    r[0].update(opportunities=0,red_zone=0,inside5=0)
    with pytest.raises(ValueError,match='Invalid'):
        pairs(r,c,include_explicit_zero=True)


def test_counting_denominator_excludes_nonbenchmark_qb_targets():
    from nfl_high_value_opportunity import counting_coverage
    s=dict(year=2026,position='QB',carries=2,targets=1)
    stats={('g','KC','p'):s}
    r=dict(year=2026,channel='targets',position='QB')
    result=counting_coverage(stats,[r],[])
    assert len(result)==1 and result[0]['channel']=='carries'
    assert result[0]['unmatched_positive']==1

def test_counting_coverage_rejects_impossible_matched_counts():
    from nfl_high_value_opportunity import counting_coverage
    with pytest.raises(ValueError,match='denominator'):
        counting_coverage({},[dict(year=2026,channel='targets',position='WR')],[])


def test_qb_competitive_rows_reconcile_official_counts_and_keep_zero():
    from nfl_high_value_opportunity import qb_competitive_rows
    s=dict(year=2026,week=1,position='QB',opp='BUF',carries=4,attempts=30)
    stats={('g','KC','p'):s,('g','KC','q'):dict(s,carries=2),
           ('g','KC','r'):dict(s,carries=0),('g','KC','x'):s}
    pbp={('g','KC','p'):dict(carries=4,carries_yardline_known=4,kneels=2,rz_carries=1,inside5_carries=1),
         ('g','KC','q'):dict(carries=2,carries_yardline_known=2,kneels=2)}
    official,competitive,excluded=qb_competitive_rows(pbp,stats)
    assert [x['opportunities'] for x in official]==[4,2,0]
    assert [x['opportunities'] for x in competitive]==[2,0,0]
    assert competitive[1]['explicit_zero_with_other_opportunity']
    assert excluded['unreconciled_carries_or_yardline']==1

def test_qb_comparison_uses_same_rows_and_fixed_weight():
    from nfl_high_value_opportunity import qb_competitive_comparison
    r,c=fixture()
    for x in r:
        x.update(position='QB',channel='carries')
    live=[dict(x,opportunities=8) for x in r]
    result,matched=qb_competitive_comparison(r,live,c)
    assert matched and result['fixed_prior_weight']==40
    assert result['summary']['2026']['red_zone']['official_volume_mae']==2
    assert result['summary']['2026']['red_zone']['competitive_volume_mae']==0
    assert result['official_only']==result['competitive_only']==0

def test_qb_incoherent_kneel_counts_rejected():
    from nfl_high_value_opportunity import qb_competitive_rows
    s=dict(year=2026,week=1,position='QB',opp='BUF',carries=2,attempts=30)
    with pytest.raises(ValueError,match='Incoherent'):
        qb_competitive_rows({('g','KC','p'):dict(carries=2,carries_yardline_known=2,kneels=3)},
                            {('g','KC','p'):s})
