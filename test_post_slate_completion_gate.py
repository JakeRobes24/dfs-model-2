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


    def test_nba_value_common_support_and_negative_points(self):
        raw = b'id,daily,blend,eligible,status,salary\n1-a,10,40,true,A,5000\n1-b,30,20,false,Q,4000\n1-c,1,2,true,A,9000\n'
        a = [dict(x) for x in self.actual]
        a[0]['actual_fd'] = 42
        a[1]['actual_fd'] = -2
        base = self.run_gate(frozen_csv=raw, expected_sha256=None, outcomes=a)
        result = self.run_gate(frozen_csv=raw, expected_sha256=None, outcomes=a,
                               nba_salary_field='salary')
        v = result.pop('nba_value_diagnostics')
        self.assertEqual(base, result)
        cheap = v['all_played']['salary_le_5000']
        self.assertEqual(cheap['outcomes']['n'], 2)
        self.assertEqual(cheap['outcomes']['hit8_n'], 1)
        self.assertEqual(cheap['outcomes']['below3_n'], 1)
        self.assertEqual(cheap['forecasts']['daily']['auc8'], 0)
        self.assertEqual(cheap['forecasts']['blend']['auc8'], 1)
        self.assertEqual(cheap['forecasts']['blend']['top_slice']['mean_value'], 8.4)
        self.assertEqual(v['eligible_played']['all']['outcomes']['n'], 1)
        self.assertIsNone(v['eligible_played']['all']['forecasts']['blend']['auc8'])

    def test_nba_value_missing_salary_and_forecast(self):
        raw = b'id,daily,blend,eligible,status,salary\n1-a,10,12,true,A,\n1-b,5,,false,Q,4500\n1-c,1,2,true,A,9000\n'
        result = self.run_gate(frozen_csv=raw, expected_sha256=None, nba_salary_field='salary')
        v = result['nba_value_diagnostics']
        self.assertEqual(v['excluded'], {'1-a': 'missing_or_invalid_salary',
                                         '1-b': 'missing_or_invalid_paired_forecast'})
        self.assertEqual(v['all_played']['all']['top_n'], 0)
        self.assertIsNone(v['all_played']['all']['forecasts']['daily']['value_mae'])
        with self.assertRaises(ValueError):
            self.run_gate(nba_salary_field='daily')

    def nba_entry_fixture(self):
        ids = [f'1-{i}' for i in range(11)]
        raw = ('id,daily,blend,eligible,status,salary\n' +
               ''.join(f'{p},10,12,true,A,5000\n' for p in ids)).encode()
        actual = [dict(id=p, participation='played', actual_fd=20, source='final box',
                       verified=True) for p in ids[:-1]]
        actual[0].update(participation='confirmed_dnp', actual_fd=0)
        entries = [
            dict(entry_id='A', group='model', player_ids=ids[:9], source='receipt A', verified=True),
            dict(entry_id='B', group='model', player_ids=ids[2:], source='receipt B', verified=True),
            dict(entry_id='C', group='personal', player_ids=ids[:9], source='receipt C', verified=True),
        ]
        return dict(expected_ids=ids, frozen_csv=raw, expected_sha256=None,
                    outcomes=actual, nba_salary_field='salary', nba_verified_entries=entries)

    def test_nba_entry_overlap_and_partial_outcome(self):
        result = self.run_gate(**self.nba_entry_fixture())
        groups = result['nba_entry_diagnostics']['groups']
        m = groups['model']
        self.assertEqual(m['unique_players'], 11)
        self.assertEqual(m['mean_pair_overlap'], 7)
        self.assertEqual(len(m['all_entry_core']), 7)
        self.assertEqual(m['core_actual_total'], 140)
        self.assertEqual(m['complete_actual_entries_n'], 1)
        self.assertEqual(m['entries'][0]['actual_total'], 160)
        self.assertEqual(m['entries'][0]['salary_total'], 45000)
        self.assertEqual(m['entries'][0]['frozen_forecast_totals']['blend'], 108)
        self.assertIsNone(m['entries'][1]['actual_total'])
        self.assertEqual(m['entries'][1]['unresolved_ids'], ['1-10'])
        self.assertIsNone(groups['personal']['mean_pair_overlap'])
        self.assertFalse(result['reconciliation_complete'])

    def test_nba_entry_rejects_unreconciled_duplicate_or_unverified(self):
        args = self.nba_entry_fixture()
        with self.assertRaises(ValueError):
            self.run_gate(**args, entries_reconciled=False)
        rows = args['nba_verified_entries']
        rows[1]['entry_id'] = rows[0]['entry_id']
        with self.assertRaises(ValueError):
            self.run_gate(**args)
        args = self.nba_entry_fixture()
        args['nba_verified_entries'][0]['verified'] = False
        with self.assertRaises(ValueError):
            self.run_gate(**args)
        args = self.nba_entry_fixture()
        args['nba_verified_entries'][0]['player_ids'][0] = '2-0'
        with self.assertRaises(ValueError):
            self.run_gate(**args)


    def test_salary_contributions_and_core_residuals_reconstruct_complete_entries(self):
        args = self.nba_entry_fixture()
        ids = args['expected_ids']
        salaries = [4000, 5000, 6000, 8000, 9000, 10000, 4000, 5000, 6000, 7000, 8000]
        args['frozen_csv'] = ('id,daily,blend,eligible,status,salary\n' +
            ''.join(f'{p},10,12,true,A,{s}\n' for p,s in zip(ids,salaries))).encode()
        args['outcomes'].append(dict(id=ids[-1], participation='played', actual_fd=-2,
                                     source='final box', verified=True))
        args['nba_verified_entries'].append(dict(entry_id='D', group='leader',
            player_ids=ids[2:], source='leader receipt', verified=True))
        result = self.run_gate(**args)['nba_entry_diagnostics']
        model = result['groups']['model']
        contributions = model['salary_contributions']
        self.assertEqual(contributions['complete_entries_n'], 2)
        self.assertAlmostEqual(sum(b['mean_actual'] for b in contributions['bands'].values()),
                               model['mean_complete_actual'])
        self.assertAlmostEqual(sum(b['mean_slots'] for b in contributions['bands'].values()), 9)
        self.assertEqual(model['entries'][0]['core']['slots'], 7)
        self.assertEqual(model['entries'][0]['noncore']['slots'], 2)
        for row in model['entries']:
            self.assertAlmostEqual(sum(b['actual'] for b in row['salary_bands'].values()), row['actual_total'])
            self.assertAlmostEqual(sum(b['salary'] for b in row['salary_bands'].values()), row['salary_total'])
            self.assertAlmostEqual(row['core']['actual_minus_forecast']['blend'] +
                                   row['noncore']['actual_minus_forecast']['blend'],
                                   row['actual_total'] - row['frozen_forecast_totals']['blend'])
        residual = model['core_noncore_residuals']['blend']
        self.assertEqual(residual['complete_paired_entries_n'], 2)
        self.assertAlmostEqual(residual['mean_core_residual'] + residual['mean_noncore_residual'],
                               model['mean_complete_actual'] - 108)
        gap = result['leader_minus_model_salary_gap']
        self.assertAlmostEqual(sum(gap['band_gaps'].values()), gap['actual_gap'])
        self.assertIsNone(result['groups']['personal']['core_noncore_residuals'])

    def test_salary_and_core_missing_support_is_explicit(self):
        args = self.nba_entry_fixture()
        args['frozen_csv'] = args['frozen_csv'].replace(b'1-0,10,12,true,A,5000',
                                                      b'1-0,10,,true,A,')
        result = self.run_gate(**args)['nba_entry_diagnostics']
        model = result['groups']['model']
        first, second = model['entries']
        self.assertEqual(first['salary_bands']['salary_unknown']['slots'], 1)
        self.assertIsNone(first['salary_total'])
        self.assertIsNone(first['noncore']['actual_minus_forecast']['blend'])
        self.assertEqual(first['noncore']['paired_support']['blend']['paired_slots'], 1)
        self.assertIsNone(second['noncore']['actual'])
        self.assertEqual(second['noncore']['unresolved_ids'], ['1-10'])
        self.assertEqual(model['salary_contributions']['complete_entries_n'], 0)
        self.assertIsNone(model['salary_contributions']['bands']['salary_le_5000']['mean_actual'])
        self.assertEqual(model['core_noncore_residuals']['blend']['complete_paired_entries_n'], 0)
        self.assertIsNone(result['leader_minus_model_salary_gap'])


if __name__ == '__main__':
    unittest.main()
