import pytest
from nfl_injury_practice_review import review

def row(year,i,practice='limited',state='positive',actual=.4):
    return dict(season=year,game=f'g{i}',team='KC',id='p',status='Questionable',practice=practice,state=state,actual=actual,baseline=.5)

def test_missing_remains_unknown_and_fit_is_prior_only():
    rows=[row(2025,i) for i in range(25)]+[row(2026,1),row(2026,2,state='missing',actual=None)]
    a=review(rows)
    q=a['coverage'][2026]['Questionable']
    assert q['lower_positive']==.5 and q['upper_positive']==1
    assert a['evaluation']['n']==1
    rows[-2]['actual']=.9
    b=review(rows)
    assert a['practice_fits']==b['practice_fits']
    assert a['evaluation']['practice_mae']<b['evaluation']['practice_mae']
    assert b['certified'] is False

def test_sparse_group_fallback():
    rows=[row(2025,i) for i in range(25)]+[row(2025,26,practice='none'),row(2026,1,practice='none')]
    a=review(rows)
    assert a['practice_fits']['none']['delta']==pytest.approx(a['pooled_delta'])

def test_invalid_and_duplicate_rejected():
    a=row(2025,1)
    with pytest.raises(ValueError,match='Duplicate'):review([a,a])
    with pytest.raises(ValueError,match='Missing'):review([dict(a,state='missing')])
    assert review([a])['status']=='insufficient_support'
