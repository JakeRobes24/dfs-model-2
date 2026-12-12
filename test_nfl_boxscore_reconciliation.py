import unittest
from decimal import Decimal
from nfl_boxscore_reconciliation import FIELDS, offensive_fd, compare_outcome

def stats(**kwargs): return {**dict.fromkeys(FIELDS,0), **kwargs}

class TestBoxScore(unittest.TestCase):
    def test_bonus_thresholds(self):
        self.assertEqual(offensive_fd(stats(pass_yards=300,rush_yards=100,rec_yards=100)), Decimal('41'))
        self.assertEqual(offensive_fd(stats(pass_yards=299,rush_yards=99,rec_yards=99)), Decimal('31.76'))
    def test_stevenson_fixture(self):
        self.assertEqual(offensive_fd(stats(rush_yards=109,rush_td=3,receptions=4,rec_yards=31,rec_td=1)),Decimal('43'))
    def test_turnovers_negative_yards(self):
        self.assertEqual(offensive_fd(stats(rush_yards=-3,lost_fumbles=1,interceptions=1)),Decimal('-3.3'))
    def test_all_channels(self):
        self.assertEqual(offensive_fd(stats(pass_td=1,rush_td=1,rec_td=1,return_td=1,offensive_fumble_td=1,two_point=1,receptions=1)),Decimal('30.5'))
    def test_missing(self):
        with self.assertRaises(ValueError): offensive_fd({'rush_yards':0})
    def test_boolean(self):
        with self.assertRaises(ValueError): offensive_fd(stats(receptions=True))
    def test_negative_count(self):
        with self.assertRaises(ValueError): offensive_fd(stats(receptions=-1))
    def test_conflict(self):
        r=compare_outcome(stats=stats(rush_yards=10),screenshot_fd=2,prior_estimate=1)
        self.assertTrue(r['conflict']); self.assertIsNone(r['review_fd'])
    def test_estimate_not_operator_verified(self):
        r=compare_outcome(stats=stats(rush_yards=10),prior_estimate=1)
        self.assertEqual(r['provenance'],'complete_box_reconstruction')
    def test_matching_screenshot(self):
        self.assertEqual(compare_outcome(stats=stats(rush_yards=10),screenshot_fd=1)['provenance'],'operator_observed')

if __name__=='__main__': unittest.main()
