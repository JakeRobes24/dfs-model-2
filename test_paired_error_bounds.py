import pytest
from paired_error_bounds import paired_error_bounds


def row(i, b, a, y=None, played=None):
    return dict(id=i, baseline=b, adjusted=a, actual=y, played=played)


def test_equal_unresolved_cannot_reverse():
    r = paired_error_bounds([row('a', 8, 10, 10, True), row('b', 3, 3)])
    assert r['lower'] == r['upper'] == 2
    assert r['adjusted_direction_guaranteed']


def test_unequal_unresolved_can_reverse():
    r = paired_error_bounds([row('a', 8, 10, 10, True), row('b', 1, 5)])
    assert (r['lower'], r['upper']) == (-2, 6)
    assert not r['adjusted_direction_guaranteed']


def test_missing_and_inactive_not_imputed():
    r = paired_error_bounds([row('a', 3, None), row('b', 4, 8, 0, False)])
    assert r['unpaired'] == r['excluded'] == 1
    assert r['observed'] == r['unresolved'] == 0


def test_unknown_participation_not_observed():
    r = paired_error_bounds([row('a', 1, 2, 2)])
    assert r['observed'] == 0 and r['uncertainty_radius'] == 1


def test_duplicate_and_nonfinite_rejected():
    with pytest.raises(ValueError):
        paired_error_bounds([row('a', 1, 2), row('a', 2, 3)])
    with pytest.raises(ValueError):
        paired_error_bounds([row('a', float('nan'), 2)])
    with pytest.raises(ValueError):
        paired_error_bounds([row('a', 1, 2, float('inf'), True)])
