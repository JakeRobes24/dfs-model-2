import pytest
from game_cluster_validation import review_game_clusters


def row(i, game='A', a=10, b=15, c=11):
    return dict(id=f'99-{i}', game=game, actual=a, baseline=b, adjusted=c)


def test_weighting_and_game_removal():
    r=review_game_clusters([row(1),row(2),row(3,'B',10,10,12)])
    assert r['improvement']==pytest.approx(2)
    assert r['equal_game_improvement']==pytest.approx(1)
    assert r['leave_one_game_out']=={'A':-2,'B':4}
    assert not r['certified']


def test_missing_values_are_excluded():
    r=review_game_clusters([row(1),row(2,a=None),row(3,c=float('nan'))])
    assert r['n']==1 and r['excluded']==2
    assert r['leave_one_game_out']=={}


def test_duplicate_ids_refused_even_if_missing():
    with pytest.raises(ValueError, match='Unique'):
        review_game_clusters([row(1,a=None),row(1)])


def test_game_identity_required():
    with pytest.raises(ValueError,match='Game identity'):
        review_game_clusters([row(1,game='')])


def test_empty_support():
    r=review_game_clusters([row(1,a=None)])
    assert r['improvement'] is None and r['n']==0 and r['excluded']==1


def test_zero_actual_and_negative_projection_preserved():
    r=review_game_clusters([row(1,a=0,b=-2,c=0)])
    assert r['improvement']==2 and r['n']==1
