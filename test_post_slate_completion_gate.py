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


    def workload_gate(self, **changes):
        raw = b'id,daily,blend,eligible,status,dm,rm\n1-a,10,15,true,A,10,15\n1-b,6,8,false,Q,6,8\n1-c,1,2,true,A,1,2\n'
        outcomes = [dict(x) for x in self.actual]
        outcomes[0].update(actual_fd=20, actual_minutes=20, minutes_verified=True)
        outcomes[1].update(actual_fd=-2, actual_minutes=4, minutes_verified=True)
        outcomes[2].update(actual_minutes=0, minutes_verified=True)
        args = dict(frozen_csv=raw, expected_sha256=hashlib.sha256(raw).hexdigest(),
                    outcomes=outcomes, workload_basis='compatible_conditional_on_playing',
                    workload_fields=dict(daily_points='daily', reviewed_points='blend',
                                         daily_minutes='dm', reviewed_minutes='rm'))
        args.update(changes)
        return self.run_gate(**args)

    def test_workload_opt_in_and_signed_actuals(self):
        self.assertNotIn('workload_diagnostics', self.run_gate())
        report = self.workload_gate()
        w = report['workload_diagnostics']
        self.assertEqual(w['all_played']['n'], 2)
        self.assertEqual(w['eligible_played']['n'], 1)
        self.assertEqual(w['all_played']['rate_changed_n'], 0)
        self.assertEqual(w['rows'][1]['actual_points'], -2)
        self.assertEqual(w['all_played']['fd_mae']['daily_points'], 9)
        self.assertEqual(w['all_played']['fd_mae']['reviewed_points'], 7.5)
        self.assertAlmostEqual(w['all_played']['mae_reduction']['minutes'], 1.5)
        self.assertAlmostEqual(w['all_played']['mae_reduction']['rate'], 0)
        self.assertEqual(w['by_adjustment']['increase_5_plus']['n'], 1)
        self.assertEqual(w['by_adjustment']['increase_1_to_5']['n'], 1)
        self.assertEqual(report['common_support']['n'], 3)

    def test_workload_unverified_minutes_and_injury(self):
        a = [dict(x) for x in self.actual]
        a[0].update(actual_minutes=20, minutes_verified=True, minutes_approximate=True)
        a[1].update(actual_minutes=4, minutes_verified=True, in_game_injury=True)
        w = self.workload_gate(outcomes=a)['workload_diagnostics']
        self.assertEqual(w['excluded'], {'1-a': 'unverified_actual_minutes'})
        self.assertEqual(w['all_played']['n'], 1)
        self.assertEqual(w['played_excluding_injuries']['n'], 0)
        self.assertIsNone(w['played_excluding_injuries']['fd_mae'])

    def test_workload_basis_and_missing_minutes(self):
        with self.assertRaises(ValueError):
            self.workload_gate(workload_basis='unknown')
        with self.assertRaises(ValueError):
            self.workload_gate(workload_fields=dict(daily_points='daily', reviewed_points='blend',
                                                   daily_minutes='daily', reviewed_minutes='rm'))
        w = self.workload_gate(outcomes=self.actual)['workload_diagnostics']
        self.assertEqual(w['all_played']['n'], 0)
        self.assertEqual(len(w['excluded']), 2)

    def test_workload_rate_changes_and_existing_support_unchanged(self):
        raw = b'id,daily,blend,eligible,status,dm,rm\n1-a,10,18,true,A,10,15\n1-b,6,8,false,Q,6,8\n1-c,1,2,true,A,1,2\n'
        a = [dict(x) for x in self.actual]
        a[0].update(actual_fd=20, actual_minutes=20, minutes_verified=True)
        a[1].update(actual_fd=-2, actual_minutes=4, minutes_verified=True)
        base = self.run_gate(frozen_csv=raw, expected_sha256=None, outcomes=a)
        report = self.workload_gate(frozen_csv=raw, expected_sha256=None, outcomes=a)
        w = report.pop('workload_diagnostics')
        self.assertEqual(base, report)
        self.assertEqual(w['all_played']['rate_changed_n'], 1)
        self.assertAlmostEqual(w['all_played']['mae_reduction']['total'],
                               w['all_played']['mae_reduction']['minutes']
                               + w['all_played']['mae_reduction']['rate'])


if __name__ == '__main__':
    unittest.main()
