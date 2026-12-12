import pytest
from nba_season_role_rate_core import mix,regime,variants
from nba_season_component_core import WEIGHTS

def test_mixture():
    assert mix({'a':2},{'a':6},.25)=={'a':3}
    with pytest.raises(ValueError):mix({'a':2},{'b':6},.25)
    with pytest.raises(ValueError):mix({'a':2},{'a':6},1.1)

def test_regime():
    assert [regime(x) for x in (-4,-3.99,0,3.99,4)]==['shift','steady','steady','steady','shift']
    with pytest.raises(ValueError):regime(float('nan'))

def test_same_minutes():
    prior={k:12. for k in WEIGHTS};prior.update(m=60.,opp=30.)
    ref={'ALL':{'rates':{k:.2 for k in (*WEIGHTS,'opp')},'conversion':.4}}
    a,b=variants(dict(position='ALL',minutes=24,prior=prior,recent=prior,shift=4),ref)
    assert a==b
    assert a['rebounds']==pytest.approx(4.8)
