import math

import numpy as np
import pytest

from nfl_multi_td_replay import multi_td_probability
from nfl_td_probability import event_probability


def test_multi_tail_matches_analytic_poisson_and_geometric():
    mu = np.array([0., .2, 1., 6.])
    actual = multi_td_probability(mu)
    assert actual == pytest.approx([1 - math.exp(-m)*(1+m) for m in mu])
    assert multi_td_probability(mu, 1) == pytest.approx((mu/(1+mu))**2)


def test_tail_keeps_same_mean_and_is_bounded_by_any_event():
    means = np.linspace(0, 3, 41)
    for shape in (0., .5, 1., 2.):
        assert (multi_td_probability(means, shape) <= event_probability(means, shape)).all()
    with pytest.raises(ValueError):
        multi_td_probability([0., -1.])
