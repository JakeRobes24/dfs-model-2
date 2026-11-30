import pytest
from nfl_qb_passing_core import coherent,direct

def test_personal_identity():
    c,y=coherent(30,100,60,750,.65,11,0,0)
    assert c==18 and y==225
    assert direct(30,100,750,7,0)==y

def test_shrink():
    c,y=coherent(30,100,60,750,.7,10,100,60)
    assert c==pytest.approx(19.5) and y==pytest.approx(219.375)
    assert direct(30,100,750,7,100)==pytest.approx(217.5)

@pytest.mark.parametrize('a,c,k',[(10,11,0),(0,0,0),(10,4,-1)])
def test_invalid(a,c,k):
    with pytest.raises(ValueError):coherent(20,a,c,50,.6,10,k,0)

def test_direct_rejects_invalid():
    with pytest.raises(ValueError):direct(30,0,0,7,0)
    with pytest.raises(ValueError):direct(float('nan'),100,750,7,0)
