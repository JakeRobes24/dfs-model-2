import hashlib
import unittest
from post_slate_completion_gate import review_contest


class GateTests(unittest.TestCase):
    def setUp(self):
        self.csv = b'id,daily,blend,eligible,status\n1-a,10,12,true,A\n1-b,5,,false,Q\n1-c,1,2,true,A\n'
        self.ids = ['1-a', '1-b', '1-c']
        self.actual = [dict(id='1-a', participation='played', actual_fd=14, source='final box', verified=True),
                       dict(id='1-b', participation='played', actual_fd=0, source='final box', verified=True),
                       dict(id='1-c', participation='confirmed_dnp', actual_fd=0, source='official inactive list', verified=True)]

    def run_gate(self, **changes):
        args = dict(contest_id='1', expected_ids=self.ids, frozen_csv=self.csv,
                    forecast_fields=['daily','blend'], outcomes=self.actual,
                    expected_sha256=hashlib.sha256(self.csv).hexdigest(),
                    capture_verified=True, entries_reconciled=True,
                    eligible_field='eligible', status_field='status')
        args.update(changes)
        return review_contest(**args)

    def test_common_support_and_missing_projection(self):
        r = self.run_gate()
        self.assertTrue(r['reconciliation_complete'])
        self.assertFalse(r['full_forecast_coverage'])
        self.assertEqual(r['common_support']['n'], 2)
        self.assertEqual(r['common_support']['mae'], {'daily':2.5,'blend':2.0})
        self.assertEqual(r['missing_forecast_ids']['blend'], ['1-b'])
        self.assertEqual(r['excluded_at_capture_but_played'][0]['id'], '1-b')

    def test_missing_outcome_not_zero(self):
        r = self.run_gate(outcomes=self.actual[:1])
        self.assertFalse(r['reconciliation_complete'])
        self.assertEqual(r['unresolved_ids'], ['1-b','1-c'])
        self.assertEqual(r['common_support']['n'], 1)

    def test_unverified_or_no_source(self):
        a = [dict(x) for x in self.actual]
        a[0]['verified'] = False
        a[2]['source'] = ''
        self.assertEqual(self.run_gate(outcomes=a)['verified_outcome_n'], 1)

    def test_injury_sensitivity_keeps_actual(self):
        a = [dict(x) for x in self.actual]
        a[0]['in_game_injury'] = True
        r = self.run_gate(outcomes=a)
        self.assertEqual(r['common_support']['n'], 2)
        self.assertEqual(r['excluding_confirmed_in_game_injuries']['n'], 1)

    def test_integrity_and_provenance(self):
        with self.assertRaises(ValueError):
            self.run_gate(expected_sha256='0'*64)
        r = self.run_gate(capture_verified=False, entries_reconciled=False, expected_sha256=None)
        self.assertIn('uncertified_capture_provenance',r['blockers'])
        self.assertIn('unverified_archive_hash',r['blockers'])
        self.assertIn('unreconciled_entries',r['blockers'])

    def test_identity_errors(self):
        with self.assertRaises(ValueError):
            self.run_gate(outcomes=self.actual+[self.actual[0]])
        with self.assertRaises(ValueError):
            self.run_gate(outcomes=[dict(self.actual[0], id='2-a')])
        with self.assertRaises(ValueError):
            self.run_gate(expected_ids=['1-a','1-a'])

    def test_missing_frozen_player_record(self):
        r = self.run_gate(expected_ids=self.ids+['1-d'])
        self.assertIn('missing_frozen_player_records',r['blockers'])
        self.assertEqual(r['unresolved_ids'], ['1-d'])

    def test_invalid_nonparticipant(self):
        a = [dict(x) for x in self.actual]
        a[2]['actual_fd'] = 1
        with self.assertRaises(ValueError):
            self.run_gate(outcomes=a)

    def test_nonparticipant_does_not_dilute_played_accuracy(self):
        r = self.run_gate()
        self.assertEqual(r['verified_nonparticipant_n'], 1)
        self.assertEqual(r['verified_played_n'], 2)
        self.assertEqual(r['played_common_support']['n'], 1)
        self.assertEqual(r['played_common_support']['mae'], {'daily':4.0,'blend':2.0})
        self.assertEqual(r['eligible_played_common_support']['n'], 1)

    def test_approximate_and_conflict_fail_closed(self):
        a = [dict(x) for x in self.actual]
        a[0]['approximate'] = True
        a[2]['evidence_conflict'] = True
        r = self.run_gate(outcomes=a)
        self.assertEqual(r['approximate_outcome_ids'], ['1-a'])
        self.assertEqual(r['conflicting_outcome_ids'], ['1-c'])
        self.assertEqual(r['unresolved_ids'], ['1-a','1-c'])
        self.assertEqual(r['common_support']['n'], 0)

    def test_eligible_requires_affirmative_value(self):
        r = self.run_gate(frozen_csv=self.csv.replace(b'true,A', b',A'), expected_sha256=None)
        self.assertEqual(r['played_common_support']['n'], 1)
        self.assertEqual(r['eligible_played_common_support']['n'], 0)
        self.assertIsNone(self.run_gate(eligible_field=None)['eligible_played_common_support'])

    def test_no_common_support(self):
        r = self.run_gate(outcomes=[self.actual[1]])
        self.assertIn('no_common_forecast_outcome_support',r['blockers'])
        self.assertIsNone(r['common_support']['mae']['daily'])


if __name__ == '__main__':
    unittest.main()
