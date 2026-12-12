import pytest
from nfl_rushing_workload_core import rushing_yards,workload_band

def test_boundaries():
    assert [workload_band(x) for x in (0,4.99,5,11.99,12)]==[0,0,1,1,2]

def test_shrinkage_and_fallback():
    ref={'all':{'yards':400,'carries':100},'0':{'yards':300,'carries':100}}
    assert rushing_yards(4,20,100,ref,20,True)==pytest.approx(16)
    assert rushing_yards(4,20,100,ref,20)==pytest.approx(18)
    assert rushing_yards(8,20,100,ref,20,True)==pytest.approx(36)
    assert rushing_yards(14,20,100,ref,0,True)==pytest.approx(70)

def test_invalid():
    ref={'all':{'yards':400,'carries':100}}
    with pytest.raises(ValueError):rushing_yards(4,0,100,ref,0)
    with pytest.raises(ValueError):rushing_yards(float('nan'),20,100,ref,20)
