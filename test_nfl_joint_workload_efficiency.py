import pandas as pd
import pytest
from nfl_joint_workload_efficiency import evaluate, rate, volume, FIELDS

def fixture():
    rows=[]
    for season in (2025,2026):
        for i in range(110):
            for metric,fields in FIELDS.items():
                row=dict(season=season,week=5,game=str(i),team='KC',id=str(i),position='RB',metric=metric,
                         actual=4.,baseline=4.,prior_n=16.,share4=.2,share2=.2,team4=20.,opp4=20.)
                for f in fields:
                    x=5. if f.endswith('yards') else (.5 if f=='receptions' else .1)
                    row.update({f+'_prior':x,f+'_pool':x,f+'_actual':4*x})
                rows.append(row)
    return pd.DataFrame(rows)

def test_constant_history_and_common_support():
    result=evaluate(fixture())
    assert result['common_support']['n']==110
    assert result['common_support']['methods']['both']==pytest.approx(0)
    for value in result['channels'].values():
        assert value['fit_volume']==[0,0]
        assert all(k==0 for k in value['fit_efficiency'].values())

def test_2026_changes_cannot_refit():
    df=fixture();a=evaluate(df)
    df.loc[df.season==2026,'actual']=20
    df.loc[df.season==2026,'receiving_yards_actual']=400
    b=evaluate(df)
    for m in FIELDS:
        assert a['channels'][m]['fit_volume']==b['channels'][m]['fit_volume']
        assert a['channels'][m]['fit_efficiency']==b['channels'][m]['fit_efficiency']

def test_zero_explicit_prior_volume():
    df=pd.DataFrame([dict(prior_n=0.,x_prior=0.,x_pool=6.,share4=0.,share2=0.,team4=20.,opp4=30.)])
    assert rate(df,'x',0).iloc[0]==0
    assert rate(df,'x',40).iloc[0]==6
    assert (volume(df,.25,.5)*rate(df,'x',40)).iloc[0]==0

def test_no_common_support_not_imputed():
    df=fixture()
    df.loc[(df.season==2026)&(df.metric=='targets'),'id']='rec'+df.loc[(df.season==2026)&(df.metric=='targets'),'id']
    assert evaluate(df)['common_support'] is None
