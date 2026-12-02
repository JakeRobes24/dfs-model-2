from collections import Counter
import pandas as pd
import pytest

from model import SLOTS, consensus
from nba_candidate_breadth import compare_candidate_structures
from slate_import import reconcile_exports
from test_nba_csv_pipeline_integration import synthetic_exports


@pytest.fixture
def pool():
    contest, daily = synthetic_exports()
    matched, _, _ = reconcile_exports(contest, daily)
    return consensus(matched)


def test_structure_comparison_preserves_scores_and_reports_all_scenarios(pool):
    before = pool.copy(deep=True)
    rosters, audit = compare_candidate_structures(
        pool, nominated_ids=['99999-1035'], core_ids=['99999-1000'],
        premium_counts=(1,), max_solves=4, time_budget_seconds=20)
    assert audit.scenario.tolist() == [
        'unrestricted', 'include:99999-1035', 'exclude:99999-1000', 'premium_count:1']
    assert audit.iloc[:3].status.eq('optimal').all()
    assert audit.iloc[3].status == 'no_roster_returned'
    assert '99999-1035' in set(rosters.loc[
        rosters.lineup.eq(audit.iloc[1].candidate_id), 'fanduel_id'])
    assert '99999-1000' not in set(rosters.loc[
        rosters.lineup.eq(audit.iloc[2].candidate_id), 'fanduel_id'])
    for _, group in rosters.groupby('lineup'):
        assert len(group) == 9 and group.fanduel_id.is_unique
        assert Counter(group.slot) == Counter(SLOTS)
        assert group.salary.sum() <= 60000
    assert len({frozenset(g.fanduel_id) for _, g in rosters.groupby('lineup')}) == rosters.lineup.nunique()
    assert audit.iloc[:3].mean_cost.ge(-1e-8).all()
    pd.testing.assert_frame_equal(pool, before)


def test_structure_budget_is_explicit(pool):
    _, audit = compare_candidate_structures(
        pool, nominated_ids=['99999-1035'], core_ids=['99999-1000'],
        premium_counts=(1, 2), max_solves=1, time_budget_seconds=5)
    assert len(audit) == 5
    assert audit.iloc[1:].status.eq('not_attempted_budget').all()


def test_reject_held_nominations(pool):
    pool.loc[pool.fanduel_id.eq('99999-1000'), 'eligible'] = False
    with pytest.raises(ValueError, match='ordinary solver eligibility'):
        compare_candidate_structures(pool, nominated_ids=['99999-1000'])

def test_review_budget_protects_late_news_window():
    from nba_candidate_breadth_ui import review_budget
    now = pd.Timestamp('2026-12-02T23:00:00Z')
    assert review_budget(now, None) == 0
    assert review_budget(now, '2026-12-02T23:14:00Z') == 0
    assert review_budget(now, '2026-12-02T23:15:15Z') == 10
    assert review_budget(now, '2026-12-02T23:30:00Z') == 30
    assert review_budget(now, '2026-12-02T23:30:00') == 0
    assert review_budget(now, None, historical_replay=True) == 30
