from datetime import date
import pytest
from test_nba_adaptive_window_capture import fixture
from nba_season_component_capture import FROZEN_FIELDS,POLICIES,compare_frozen_season_components
from nba_shadow_multislate import compare_across_slates

def test_capture_replay_and_control():
    p,r=fixture()
    assert p.adjusted_fd_points.iloc[0]==36
    assert set(FROZEN_FIELDS)<=set(r)
    # 6 game history: four 24-minute and two 36-minute games.
    assert p.shadow_season_personal_fd.iloc[0]==pytest.approx(30*(20+5*1.2+4*1.5+3-2)/28)
    assert compare_frozen_season_components(r)['Paired players'].tolist()==[1,1,1]

def test_tamper_and_uncertainty():
    _,r=fixture()
    for bad in [r.assign(shadow_season_pooled_fd=99),r.assign(shadow_season_components_json='{}'),r.assign(shadow_season_captured_at='2026-12-01T20:01:00Z'),r.assign(replay_daily_sha256='invalid')]:
        assert compare_frozen_season_components(bad)['Paired players'].tolist()==[0,0,0]
    p,r=fixture(injury='Q')
    assert p[list(POLICIES.values())].isna().all().all()
    assert compare_frozen_season_components(r)['Paired players'].tolist()==[0,0,0]

def test_period_separation():
    p,_=fixture(date(2026,11,29))
    assert not set(FROZEN_FIELDS)&set(p)
    for day,period in [(date(2026,11,30),'Exploratory'),(date(2026,12,1),'Prospective')]:
        _,r=fixture(day)
        _,a=compare_across_slates(r)
        rows=a.loc[a.Policy.isin(POLICIES)]
        assert len(rows)==3 and rows.Period.eq(period).all()
        if period=='Prospective':assert rows['Review status'].eq('Insufficient prospective evidence').all()
