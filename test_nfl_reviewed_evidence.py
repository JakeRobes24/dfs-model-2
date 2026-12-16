"""Controlled acceptance for the opt-in NFL reviewed mean path."""
import base64
from hashlib import sha256
import json

import pytest

from nfl_daily_audit import audit_nfl_daily
from nfl_full_pool_challenger import optimize_reviewed_nfl
from nfl_reviewed_evidence import PUBLISHED_BASIS, REVIEWED_EXPORT_ORIGINS, SCORE_BASIS
from test_nfl_full_pool_challenger import classic, single


def digest(raw):
    return sha256(raw).hexdigest()


def test_daily_fantasy_fuel_domain_and_model_are_distinct_from_daily_export():
    from nfl_reviewed_evidence import _baseline_lineage

    assert not _baseline_lineage('dailyfantasyfuel.com')
    assert not _baseline_lineage('Daily Fantasy Fuel internal')
    for source in ('DAILY export', 'FanDuel Research', 'numberFire projections'):
        assert _baseline_lineage(source)


@pytest.fixture(autouse=True)
def control_export_origins(monkeypatch):
    monkeypatch.setitem(REVIEWED_EXPORT_ORIGINS, 'alpha.example', 'alpha')
    monkeypatch.setitem(REVIEWED_EXPORT_ORIGINS, 'beta.example', 'beta')
    monkeypatch.setitem(REVIEWED_EXPORT_ORIGINS, 'alpha-mirror.example', 'alpha')


def roster_row(p, clock='2026-11-26T12:00:00Z', state='active'):
    return dict(player_id=p['player_id'], team=p['team'], game=p['game'],
                status=state, official=True, source='Controlled official roster fixture',
                record_id=f"{p['player_id']}-{clock}-{state}", published_at=clock, observed_at=clock)


def capture(fixture, row, value, domain, observed, published=None, **changes):
    source = f'https://{domain}/fan-duel/export'
    document = dict(contest_id=fixture['contest_id'], slate_date=fixture['slate_date'], **SCORE_BASIS,
                    source_url=source, published_at=published, rows=[{**row, 'projection_fd': value, **changes}])
    raw = json.dumps(document, sort_keys=True).encode()
    return dict(source=source, sha256=digest(raw),
                observed_at=observed, payload_b64=base64.b64encode(raw).decode())


def source_row(pid, current, family, prior=None):
    return dict(player_id=pid, capture_sha256=current['sha256'], source_family=family,
                prior_capture_sha256=prior['sha256'] if prior else None, **SCORE_BASIS,
                permission_reviewed=True, independence_reviewed=True, original_export_reviewed=True,
                reviewer='Control reviewer', basis_evidence='Structured original FanDuel expected-points control',
                original_export_evidence='Exact native export bytes in the controlled scenario',
                lineage_evidence='Independently generated control exports',
                projection_lineages=[family],
                role_evidence='Verified current role in control')


def published_source(args, row, family, value, statistic='projection'):
    original = capture(args, row, value, f'{family}.example',
                       '2026-11-26T14:00:00Z', '2026-11-26T13:30:00Z')
    doc = json.loads(base64.b64decode(original['payload_b64']))
    doc.update(forecast_statistic=statistic, availability_basis='undocumented')
    raw = json.dumps(doc).encode()
    original.update(sha256=digest(raw), payload_b64=base64.b64encode(raw).decode())
    reviewed = dict(source_row(row['player_id'], original, family), **PUBLISHED_BASIS,
                    comparability_evidence='Exact original schedule and FD scoring',
                    workload_evidence='Verified same role and workload scenario')
    return original, reviewed


def setup(*, difference=1, sport_format='single', position='WR'):
    if sport_format == 'single':
        contest, daily, args = single()
        contest = contest.replace(b'Player 6,WR,', f'Player 6,{position},'.encode())
        daily = daily.rsplit(b'\n', 1)[0]
        args['daily_capture']['daily_sha256'] = digest(daily)
    else:
        contest, daily, args = classic()
    args['evidence'] = []
    args.update(number=1, challenge_each=False)
    audit = audit_nfl_daily(contest, daily, single_game=args['single_game'], contest_id=args['contest_id'])
    players = audit['players']
    (gap,) = [p for p in players if p['projection_fd'] is None]
    pid = gap['player_id']
    row = {k: gap[k] for k in ('player_id', 'player', 'team', 'game', 'salary')}
    row.update(position=gap['positions'][0], provider_player_id=f'control-{pid}')
    prior = capture(args, row, 7, 'alpha.example', '2026-11-26T13:10:00Z')
    current = capture(args, row, 25, 'alpha.example', '2026-11-26T14:00:00Z')
    corroborating = capture(args, row, 25 + difference, 'beta.example',
                            '2026-11-26T14:03:00Z', '2026-11-26T13:30:00Z')
    bundle = dict(contest_id=args['contest_id'], slate_date=args['slate_date'], cutoff_utc=args['cutoff_utc'],
                  contest_sha256=digest(contest), daily_sha256=digest(daily), captures=[prior, current, corroborating],
                  rows=[source_row(pid, current, 'alpha', prior), source_row(pid, corroborating, 'beta')])
    args['game_day_roster_evidence'] = [roster_row(p) for p in players]
    return contest, daily, args, bundle, pid, players, row


@pytest.mark.parametrize(('sport_format', 'position'), [('single', 'K'), ('single', 'DEF'), ('classic', 'DEF')])
def test_clockless_independent_gap_reaches_native_solver_and_original_daily_is_untouched(sport_format, position):
    from nfl_full_pool_challenger import reviewed_mean_effects

    contest, daily, args, bundle, pid, players, _ = setup(sport_format=sport_format, position=position)
    strict = optimize_reviewed_nfl(contest, daily, **args)
    assert strict['status'] == 'blocked_by_incomplete_review'
    assert strict['review']['unresolved'][0]['reason'] == 'missing_reviewed_score'
    assert 'reviewed_gap_evidence' not in strict['review']
    result = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert result['status'] == 'complete'
    accepted = {p['player_id']: p for p in result['review']['accepted_players']}
    assert accepted[pid]['projection_fd'] == 25.5
    assert accepted[pid]['score_origin'] == 'reviewed_independent_mean_gap'
    assert digest(daily) == result['review']['daily_sha256']
    assert all(accepted[p['player_id']]['projection_fd'] == p['projection_fd']
               for p in players if p['player_id'] != pid)
    audit = result['review']['reviewed_gap_evidence']['rows'][pid]
    first, _ = audit['source_records']
    assert first['published_at'] is None and first['freshness_basis'] == 'observed_value_change'
    assert first['freshness_lower_bound'] == '2026-11-26T13:10:00+00:00'
    candidate, = result['candidates']
    assert pid in candidate['player_ids']
    row, = reviewed_mean_effects(result)['players']
    seat, = row['optimizer_seats']
    assert row['applied_to_score'] and row['native_mean_fd']==25.5
    assert row['source_records']==audit['source_records'] and row['original_daily_fd'] is None
    assert seat['objective_fd']==pytest.approx(25.5*(1.5 if args['single_game'] else 1))
    if args['single_game']:
        assert next(e['id'] for e in candidate['entries'] if e['slot'] == 'MVP') == pid
        assert candidate['salary'] == 34000
        assert candidate['projected_fd'] == 88.25
    else:
        assert next(e['slot'] for e in candidate['entries'] if e['id'] == pid) == 'DEF'


@pytest.mark.parametrize(('daily_fd','bound','expected'), [(23, True, 25.5), (10, True, 10), (23, False, 23)])
def test_explicit_baseline_review_reaches_native_score_and_seat(daily_fd, bound, expected):
    from nfl_full_pool_challenger import reviewed_mean_effects

    contest, daily, args, bundle, pid, _, _ = setup()
    daily += f'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,{daily_fd},,,'.encode()
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    old = optimize_reviewed_nfl(contest, daily, **args)
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=daily_fd, decision='use_reviewed_mean',
        reviewer='Control reviewer', reason='Explicit test of a reviewed baseline',
        source_record_ids=[row['capture_sha256'] for row in bundle['rows']] if bound else ['bad-capture'])]
    result = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    after = {r['player_id']:r for r in result['review']['accepted_players']}
    assert after[pid]['projection_fd'] == expected
    assert result['review']['daily_sha256'] == digest(daily)
    row, = reviewed_mean_effects(result)['players']
    if expected != daily_fd:
        assert row['applied_to_score'] and row['delta_fd'] == 2.5
        assert row['optimizer_seats'][0]['objective_fd'] == 25.5*1.5
        assert result['candidates'][0]['projected_fd'] > old['candidates'][0]['projected_fd']
    else:
        assert not row['applied_to_score'] and result['candidates'] == old['candidates']


def test_large_daily_conflict_can_be_resolved_before_reports_without_certifying_activity():
    contest, daily, args, bundle, pid, _, _ = setup()
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,6.7,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    args['game_day_roster_evidence'] = []
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=6.7, decision='use_reviewed_mean',
        reviewer='Control reviewer', reason='Documented independently supported role',
        daily_conflict_evidence='Verified role supports materially different usage from the original DAILY in control',
        source_record_ids=[row['capture_sha256'] for row in bundle['rows']])]
    strict = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert strict['status'] == 'blocked_by_incomplete_review'
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle,
                                   pre_report_provisional=True)
    native = next(p for p in output['review']['accepted_players'] if p['player_id'] == pid)
    assert native['projection_fd'] == 25.5 and pid in output['candidates'][0]['player_ids']
    assert output['scoped_fallback']['official_availability_pending'] and not output['certified']
    assert output['review']['daily_sha256'] == digest(daily)


def test_deep_source_spread_requires_a_separate_documented_resolution():
    contest, daily, args, bundle, pid, _, _ = setup(difference=5)
    approval = dict(player_id=pid, reviewer='Control', reason='Both methods compared',
                    source_record_ids=[r['capture_sha256'] for r in bundle['rows']])
    bundle['moderate_reviews'] = [approval]
    before = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert before['review']['reviewed_gap_evidence']['rows'][pid]['decision'] == 'heightened_scrutiny_required'
    approval['disagreement_evidence'] = 'Verified compatible role and usage difference explains spread in the control.'
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert output['review']['reviewed_gap_evidence']['rows'][pid]['reviewed_gap_fd'] == 27.5
    assert pid in output['candidates'][0]['player_ids']


@pytest.mark.parametrize(('second', 'statistic', 'expected'), [(18.8, 'projection', 18.7),
    (22, 'projection', 6.7), (18.8, 'median', 6.7)])
def test_published_projection_baseline_preserves_uncertainty(second, statistic, expected):
    from nfl_full_pool_challenger import reviewed_mean_effects

    contest, daily, args, bundle, pid, _, row = setup()
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,6.7,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    bundle['captures'], bundle['rows'] = [], []
    for family, value, definition in (('alpha', 18.6, 'projection'), ('beta', second, statistic)):
        original, reviewed = published_source(args, row, family, value, definition)
        bundle['captures'].append(original)
        bundle['rows'].append(reviewed)
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=6.7, decision='use_reviewed_projection',
        reviewer='Control reviewer', reason='Retain original forecast and review supporting workload',
        daily_conflict_evidence='Independent board roles explain the substantial baseline conflict.',
        source_record_ids=[row['capture_sha256'] for row in bundle['rows']])]
    args['game_day_roster_evidence'] = []
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle,
                                   pre_report_provisional=True)
    assert next(r['projection_fd'] for r in output['review']['accepted_players'] if r['player_id']==pid) == pytest.approx(expected)
    effects, = reviewed_mean_effects(output)['players']
    assert effects['native_mean_fd'] is None
    if expected != 6.7:
        assert effects['native_published_projection_fd'] == pytest.approx(18.7)
        assert effects['optimizer_seats'] and effects['source_records'][0]['availability_basis']=='undocumented'


@pytest.mark.parametrize(('second', 'review', 'expected'), [
    (26, None, 25.5), (27.5, None, None), (27.5, 'exact', 26.25),
    (30, 'exact', 27.5), (30, 'wrong_ids', None),
])
def test_missing_daily_published_projections_require_strong_or_documented_agreement(second, review, expected):
    from nfl_full_pool_challenger import reviewed_mean_effects

    contest, daily, args, bundle, pid, _, row = setup()
    bundle['captures'], bundle['rows'] = map(list, zip(published_source(args, row, 'alpha', 25),
                                                      published_source(args, row, 'beta', second)))
    if review:
        bundle['moderate_reviews'] = [dict(player_id=pid, reviewer='Control', reason='Compared distinct boards',
            source_record_ids=[r['capture_sha256'] for r in bundle['rows']] if review == 'exact' else ['different'],
            disagreement_evidence='The independent boards use the currently reviewed workload.')]
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    effect, = reviewed_mean_effects(output)['players']
    assert effect['original_daily_fd'] is None and effect['native_mean_fd'] is None
    assert output['review']['daily_sha256'] == digest(daily)
    if expected is None:
        assert not effect['applied_to_score'] and not output['candidates']
        assert effect['mean_review'] == 'published_projection_gap_requires_documented_spread'
    else:
        assert effect['native_published_projection_fd'] == pytest.approx(expected)
        assert effect['optimizer_seats'] and pid in output['candidates'][0]['player_ids']


def test_published_gap_preserves_final_and_provisional_roster_guards():
    contest, daily, args, bundle, pid, players, row = setup()
    bundle['captures'], bundle['rows'] = map(list, zip(published_source(args, row, 'alpha', 25),
                                                      published_source(args, row, 'beta', 26)))
    args['game_day_roster_evidence'] = []
    strict = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert not strict['candidates']
    provisional = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle,
                                        pre_report_provisional=True)
    assert not provisional['certified'] and provisional['scoped_fallback']['official_availability_pending']
    assert pid in provisional['candidates'][0]['player_ids']

    args['game_day_roster_evidence'] = [roster_row(p, state='inactive' if p['player_id'] == pid else 'active')
                                        for p in players]
    final = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert pid in final['review']['excluded_out_ids']
    assert all(pid not in candidate['player_ids'] for candidate in final['candidates'])
    mixed = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle,
                                  pre_report_provisional=True)
    assert pid in mixed['review']['excluded_out_ids']
    assert any(rejection['player_id'] == pid and rejection['reason'] == 'provisional_availability_hold'
               for rejection in mixed['review']['reviewed_gap_evidence']['rejected_evidence'])


def test_published_gap_cannot_use_expected_mean_as_a_second_published_vote():
    contest, daily, args, bundle, pid, _, row = setup()
    original, reviewed = published_source(args, row, 'beta', 26)
    bundle['captures'][-1], bundle['rows'][-1] = original, reviewed
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert not output['candidates']
    assert output['review']['reviewed_gap_evidence']['rows'][pid]['decision'] == (
        'published_projection_gap_incompatible_forecast_definitions')


def test_published_baseline_requires_two_published_forecasts():
    contest, daily, args, bundle, pid, _, row = setup()
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,23,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    bundle['captures'][-1], bundle['rows'][-1] = published_source(args, row, 'beta', 26)
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=23, decision='use_reviewed_projection',
        reviewer='Control', reason='Check source comparability',
        source_record_ids=[ref['capture_sha256'] for ref in bundle['rows']])]
    result = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    review = result['review']['reviewed_gap_evidence']['rows'][pid]
    assert review['decision'] == 'published_projection_baseline_incompatible_forecast_definitions'
    assert len(review['source_records']) == 2
    assert next(p for p in result['review']['accepted_players'] if p['player_id'] == pid)['projection_fd'] == 23


@pytest.mark.parametrize('fault', [None, 'shared', 'inactive', 'unbound'])
def test_candidate_deep_published_forecasts_need_exact_separate_current_workload(monkeypatch, fault):
    monkeypatch.setitem(REVIEWED_EXPORT_ORIGINS, 'gamma.example', 'gamma')
    contest, daily, args, bundle, pid, players, row = setup(position='RB')
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,23,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    primary, alternate = published_source(args, row, 'alpha', 25), published_source(args, row, 'beta', 31)
    witness = capture(args, row, 20, 'gamma.example', '2026-11-26T14:00:00Z',
                      '2026-11-26T13:35:00Z', components={'rushing_attempts': 16})
    bundle['captures'] = [primary[0], alternate[0], witness]
    bundle['rows'] = [primary[1], alternate[1]]
    forecast_ids = [item['capture_sha256'] for item in bundle['rows']]
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=23, decision='use_reviewed_projection',
        reviewer='Control', reason='Exact independent forecasts', source_record_ids=forecast_ids,
        daily_conflict_evidence='Controlled positive carry workload differs from DAILY')]
    bundle['moderate_reviews'] = [dict(player_id=pid, reviewer='Control', reason='Reviewed forecasts',
        source_record_ids=forecast_ids, disagreement_evidence='Independent models have different touchdown rates')]
    deep = dict(forecast_ids=forecast_ids, reviewer='Control', reason='Resolved with independent workload',
                disagreement_evidence='Touchdown assumption', daily_conflict_evidence='Verified carries',
                role_witness=dict(capture_sha256=witness['sha256'], metric='rushing_attempts',
                    permission_reviewed=True, independence_reviewed=True,
                    projection_lineages=['alpha' if fault == 'shared' else 'gamma'],
                    lineage_evidence='Separate control generator', reason='Reparsed carry forecast'))
    if fault == 'unbound':
        deep['forecast_ids'] = forecast_ids[:1]
    bundle['admission_policy'] = dict(version='admission-v1', reviews={pid: {'deep': deep}})
    if fault == 'inactive':
        args['game_day_roster_evidence'] = [roster_row(player, state='inactive' if player['player_id'] == pid
                                                     else 'active') for player in players]
    result = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    native = result['review']['reviewed_gap_evidence']['rows'].get(pid)
    if fault == 'inactive':
        assert pid in result['review']['excluded_out_ids'] and native is None
    elif fault:
        assert native['reviewed_baseline_fd'] is None
    else:
        assert native['reviewed_baseline_fd'] == 28
        assert native['deep_workload_witness']['value'] == 16
        assert pid in result['candidates'][0]['player_ids']

def test_existing_bounded_role_review_preserves_its_own_score_provenance():
    from nfl_full_pool_challenger import reviewed_mean_effects

    contest, daily, args, bundle, pid, _, _ = setup()
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,23,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    bundle['captures'] = bundle['captures'][:2]
    bundle['rows'] = bundle['rows'][:1]
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=23, decision='use_bounded_role_review',
        reviewer='Control', reason='Existing bounded candidate workflow',
        source_record_ids=[bundle['rows'][0]['capture_sha256']], daily_conflict_evidence='Current forecast differs',
        workload_evidence='Verified workload', role_support_evidence='Independent current-role observations')]
    result = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    native = next(p for p in result['review']['accepted_players'] if p['player_id'] == pid)
    assert native['score_origin'] == 'candidate_role_supported_projection_baseline'
    assert native['projection_fd'] == pytest.approx(23.4)
    evidence, = reviewed_mean_effects(result)['players']
    assert evidence['native_mean_fd'] is None and evidence['native_role_supported_fd'] == pytest.approx(23.4)
    assert evidence['optimizer_seats']


@pytest.mark.parametrize(('difference', 'reviewed', 'expected'), [
    (2, False, 'strong_agreement'), (2.25, False, 'moderate_agreement_needs_review'),
    (3, False, 'moderate_agreement_needs_review'), (3, True, 'moderate_agreement_reviewed'),
    (4, True, 'moderate_agreement_reviewed'), (4.01, True, 'heightened_scrutiny_required'),
    (5, True, 'heightened_scrutiny_required'),
])
def test_review_bands_preserve_the_same_native_median_method(difference, reviewed, expected):
    contest, daily, args, bundle, pid, _, _ = setup(difference=difference)
    if reviewed:
        bundle['moderate_reviews'] = [dict(player_id=pid, reviewer='Control', reason='Both methods compared',
                                           source_record_ids=[r['capture_sha256'] for r in bundle['rows']])]
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    row = output['review']['reviewed_gap_evidence']['rows'][pid]
    assert row['decision'] == expected
    if expected in {'strong_agreement', 'moderate_agreement_reviewed'}:
        assert row['reviewed_gap_fd'] == 25 + difference / 2
        assert output['status'] == 'complete'
    else:
        assert row['reviewed_gap_fd'] is None
        assert output['status'] == 'blocked_by_incomplete_review'


@pytest.mark.parametrize(('fault', 'reason'), [
    ('stale', 'stale_forecast_or_change_boundary'), ('future', 'future_capture'),
    ('wrong_game', 'source_identity_or_salary_mismatch'), ('conditional', 'incompatible_forecast_basis'),
    ('median', 'incompatible_forecast_basis'), ('P85', 'incompatible_forecast_basis'),
    ('same_value', 'missing_verified_change_interval'), ('bad_hash', 'invalid_capture_bytes'),
    ('same_family', 'conflicting_or_duplicate_family'), ('shared_upstream', 'shared_projection_lineage'),
    ('baseline_lineage', 'unverified_independent_lineage'), ('unknown_origin', 'unsupported_original_export_origin'),
    ('wrong_original_url', 'capture_source_mismatch'), ('missing_raw_basis', 'incompatible_forecast_basis'),
    ('renamed_family', 'source_family_origin_mismatch'), ('missing_permission', 'missing_source_review'),
    ('changed_provider_id', 'missing_or_conflicting_provider_identity'),
    ('official_unknown', 'requires_confirmed_active'),
    ('later_teammate_inactive', 'predates_official_team_news'),
    ('later_teammate_clearance', 'predates_official_team_news'),
])
def test_unqualified_evidence_is_audited_without_solver_admission(fault, reason):
    contest, daily, args, bundle, pid, players, row = setup()
    prior, current, beta = bundle['captures']
    if fault == 'stale':
        prior['observed_at'] = '2026-11-25T12:00:00Z'
    elif fault == 'future':
        current['observed_at'] = '2026-11-26T16:01:00Z'
    elif fault == 'wrong_game':
        row['game'] = 'BUF@KC'
        beta = capture(args, row, 26, 'beta.example', beta['observed_at'], '2026-11-26T13:30:00Z')
        bundle['captures'][2] = beta
        bundle['rows'][1] = source_row(pid, beta, 'beta')
    elif fault in {'conditional', 'median', 'P85'}:
        changes = {'conditional_on_playing': True} if fault == 'conditional' else {'forecast_statistic': fault}
        beta = capture(args, row, 26, 'beta.example', beta['observed_at'], '2026-11-26T13:30:00Z',
                       **changes)
        bundle['captures'][2] = beta
        bundle['rows'][1] = source_row(pid, beta, 'beta')
    elif fault == 'same_value':
        # Distinct raw bytes with no changed numerical value.
        prior = capture(args, row, 25, 'alpha.example', prior['observed_at'], note='cosmetic refresh')
        bundle['captures'][0] = prior
        bundle['rows'][0] = source_row(pid, current, 'alpha', prior)
    elif fault == 'bad_hash':
        current['payload_b64'] = base64.b64encode(b'other source content').decode()
    elif fault == 'same_family':
        beta = capture(args, row, 26, 'alpha-mirror.example', beta['observed_at'], '2026-11-26T13:30:00Z')
        bundle['captures'][2] = beta
        bundle['rows'][1] = source_row(pid, beta, 'alpha')
    elif fault == 'shared_upstream':
        bundle['rows'][0]['projection_lineages'] = ['Alpha', 'Shared model']
        bundle['rows'][1]['projection_lineages'] = ['Beta', 'shared-model']
    elif fault == 'baseline_lineage':
        bundle['rows'][1]['projection_lineages'] = ['numberFire derivative']
    elif fault == 'unknown_origin':
        beta['source'] = 'https://unknown.example/fan-duel/export'
    elif fault == 'wrong_original_url':
        beta['source'] += '?other-export=true'
    elif fault == 'missing_raw_basis':
        raw = json.loads(base64.b64decode(beta['payload_b64']))
        del raw['forecast_statistic']
        raw = json.dumps(raw).encode()
        beta.update(sha256=digest(raw), payload_b64=base64.b64encode(raw).decode())
        bundle['rows'][1] = source_row(pid, beta, 'beta')
    elif fault == 'renamed_family':
        bundle['rows'][1]['source_family'] = 'gamma'
    elif fault == 'missing_permission':
        bundle['rows'][1]['permission_reviewed'] = False
    elif fault == 'changed_provider_id':
        prior = capture(args, row, 7, 'alpha.example', prior['observed_at'], provider_player_id='different')
        bundle['captures'][0] = prior
        bundle['rows'][0] = source_row(pid, current, 'alpha', prior)
    elif fault == 'official_unknown':
        args['game_day_roster_evidence'] = [r for r in args['game_day_roster_evidence'] if r['player_id'] != pid]
    elif fault == 'later_teammate_inactive':
        mate = next(p for p in players if p['team'] == row['team'] and p['player_id'] != pid)
        args['game_day_roster_evidence'].append(roster_row(mate, '2026-11-26T15:30:00Z', 'inactive'))
    elif fault == 'later_teammate_clearance':
        mate = next(p for p in players if p['team'] == row['team'] and p['player_id'] != pid)
        original_lines = contest.decode().splitlines()
        for i, line in enumerate(original_lines):
            if line.startswith(mate['player_id'] + ','):
                original_lines[i] = line.replace(',KC@BUF,,', ',KC@BUF,Q,')
        contest = '\n'.join(original_lines).encode()
        bundle['contest_sha256'] = digest(contest)
        assert next(p for p in audit_nfl_daily(contest, daily, single_game=True, contest_id=args['contest_id'])['players']
                    if p['player_id'] == mate['player_id'])['status'] == 'q'
        args['game_day_roster_evidence'] = [r for r in args['game_day_roster_evidence']
                                           if r['player_id'] != mate['player_id']]
        args['game_day_roster_evidence'].append(roster_row(mate, '2026-11-26T15:30:00Z'))
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert output['status'] == 'blocked_by_incomplete_review'
    assert not output['candidates']
    audit = output['review']['reviewed_gap_evidence']
    assert (reason in {record['reason'] for record in audit['rejected_evidence']}
            or (pid in audit['rows'] and reason == audit['rows'][pid]['decision']))


def test_scoped_nfl_missing_score_hold_keeps_rankings_provisional_and_cannot_hold_unverified_roster():
    contest, daily, args, _, pid, _, _ = setup()
    result = optimize_reviewed_nfl(contest, daily, **args, scoped_missing_score_ids=[pid])
    assert result['status'] == 'scoped_partial_pool'
    assert result['scoped_fallback']['held_ids'] == [pid]
    assert not result['review']['ready'] and not result['certified']
    assert pid not in result['candidates'][0]['player_ids']
    args['game_day_roster_evidence'] = [r for r in args['game_day_roster_evidence'] if r['player_id'] != pid]
    blocked = optimize_reviewed_nfl(contest, daily, **args, scoped_missing_score_ids=[pid])
    assert blocked['status'] == 'blocked_by_incomplete_review'
    assert not blocked['candidates']


def test_verified_team_defense_has_no_individual_activity_requirement():
    from nfl_full_pool_challenger import reviewed_mean_effects

    contest, daily, args, bundle, pid, players, _ = setup(sport_format='classic', position='DEF')
    args['game_day_roster_evidence'] = [roster_row(player) for player in players if player['player_id'] != pid]
    result = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    roster = {row['player_id']: row for row in result['review']['roster_review']['rows']}
    assert roster[pid]['decision'] == 'verified_team_unit'
    assert roster[pid]['latest_record_ids'] == []
    effect, = reviewed_mean_effects(result)['players']
    assert effect['native_mean_fd'] == 25.5
    assert effect['optimizer_seats'][0]['slot'] == 'DEF'
    args['game_day_roster_evidence'] = []
    held = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert not held['candidates']
    assert held['review']['reviewed_gap_evidence']['rejected_evidence'][0]['reason'] == 'requires_confirmed_active'


def test_one_boards_upstream_is_the_other_boards_provider_family():
    contest, daily, args, bundle, pid, _, _ = setup()
    bundle['rows'][0]['projection_lineages'] = ['alpha original model']
    bundle['rows'][1]['projection_lineages'] = ['alpha']
    output = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert output['review']['reviewed_gap_evidence']['rows'][pid]['decision'] == 'shared_projection_lineage'
    assert not output['candidates']


@pytest.mark.parametrize(('second','explicit','expected'), [(17, True, 15.5), (17, False, 12), (20, True, 12)])
def test_admission_v1_published_moderate_requires_exact_separate_reviews(second, explicit, expected):
    from research_admission import VERSION

    contest, daily, args, bundle, pid, _, row = setup()
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,12,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    bundle['captures'], bundle['rows'] = map(list, zip(published_source(args, row, 'alpha', 14),
                                                      published_source(args, row, 'beta', second)))
    hashes = [r['capture_sha256'] for r in bundle['rows']]
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=12, decision='use_reviewed_projection',
        reviewer='Control', reason='Existing baseline', source_record_ids=hashes,
        daily_conflict_evidence='Separate opportunity review' if explicit else '')]
    bundle['moderate_reviews'] = [dict(player_id=pid, reviewer='Control', reason='Independent comparable boards',
        source_record_ids=hashes, disagreement_evidence='Reviewed within-role differences')] if explicit else []
    default = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    assert next(p['projection_fd'] for p in default['review']['accepted_players'] if p['player_id']==pid) == 12
    bundle['admission_policy'] = dict(version=VERSION, reviews={})
    candidate = optimize_reviewed_nfl(contest, daily, **args, reviewed_projection_evidence=bundle)
    score = next(p for p in candidate['review']['accepted_players'] if p['player_id']==pid)
    assert score['projection_fd'] == expected
    if expected != 12:
        assert score['score_origin'] == 'reviewed_published_projection_baseline'
        assert set(score['score_source_record_ids']) == set(hashes)
        assert pid in candidate['candidates'][0]['player_ids']


@pytest.mark.parametrize('problem', [None, 'shared_lineage', 'no_workload', 'inactive'])
def test_admission_v1_bounded_workload_is_independent_and_never_a_second_vote(problem):
    from research_admission import VERSION

    contest, daily, args, bundle, pid, players, row = setup()
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,23,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    forecast = capture(args, row, 25, 'alpha.example', '2026-11-26T14:00:00Z','2026-11-26T13:30:00Z')
    witness = capture(args, row, 25, 'beta.example', '2026-11-26T14:00:00Z','2026-11-26T13:30:00Z',
                      components={} if problem=='no_workload' else {'targets': 8})
    bundle['captures'] = [forecast,witness]
    bundle['rows'] = [source_row(pid,forecast,'alpha')]
    bundle['baseline_reviews'] = [dict(player_id=pid, daily_fd=23, decision='use_bounded_role_review',
        reviewer='Control', reason='Existing bounded action', source_record_ids=[forecast['sha256']],
        daily_conflict_evidence='DAILY review', workload_evidence='Dated role opportunity',
        role_support_evidence='Current role corroborated')]
    bundle['admission_policy'] = dict(version=VERSION, reviews={pid:dict(bounded=dict(reviewer='Control',
        reason='Exact captures', role_evidence='Dated role support', forecast_id=forecast['sha256'],
        role_witness=dict(capture_sha256=witness['sha256'], metric='targets', permission_reviewed=True,
                          independence_reviewed=True, projection_lineages=['alpha' if problem=='shared_lineage' else 'beta'],
                          reason='Exact role workload', lineage_evidence='Separate source')))})
    if problem=='inactive':
        args['game_day_roster_evidence'] = [roster_row(p,state='inactive' if p['player_id']==pid else 'active') for p in players]
    result = optimize_reviewed_nfl(contest,daily,**args,reviewed_projection_evidence=bundle)
    score = next((p for p in result['review']['accepted_players'] if p['player_id']==pid),None)
    if not problem:
        assert score['projection_fd'] == pytest.approx(23.4)
        assert score['score_source_record_ids'] == [forecast['sha256']]
    elif problem=='inactive':
        assert score is None
    else:
        assert score['projection_fd'] == 23
        assert result['review']['reviewed_gap_evidence']['rejected_evidence']


def test_admission_v1_nfl_neutral_published_reference_preserves_expected_group(monkeypatch):
    from research_admission import VERSION

    monkeypatch.setitem(REVIEWED_EXPORT_ORIGINS, 'gamma.example', 'gamma')
    contest,daily,args,bundle,pid,_,row = setup()
    distinct, reviewed = published_source(args, row, 'gamma', 25.5)
    bundle['captures'].append(distinct)
    bundle['rows'].append(reviewed)
    default = optimize_reviewed_nfl(contest,daily,**args,reviewed_projection_evidence=bundle)
    assert not default['candidates']
    group = dict(reviewer='Control',reason='Exact compatible group',role_evidence='Same role',
                 comparability_evidence='Near estimate of a different statistic',basis='expected',
                 voting_ids=[r['capture_sha256'] for r in bundle['rows'][:2]],reference_ids=[distinct['sha256']])
    bundle['admission_policy'] = dict(version=VERSION,reviews={pid:dict(group=group)})
    candidate = optimize_reviewed_nfl(contest,daily,**args,reviewed_projection_evidence=bundle)
    scored = next(p for p in candidate['review']['accepted_players'] if p['player_id']==pid)
    assert scored['projection_fd'] == 25.5 and set(scored['score_source_record_ids']) == set(group['voting_ids'])
    native = candidate['review']['reviewed_gap_evidence']['rows'][pid]
    assert distinct['sha256'] in native['group_reconciliation']['nonvoting']


def test_admission_v1_retains_zero_daily_in_the_missing_review_queue():
    from research_admission import VERSION

    contest,daily,args,bundle,pid,_,_ = setup()
    daily += b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,0,,,'
    bundle['daily_sha256'] = args['daily_capture']['daily_sha256'] = digest(daily)
    bundle.update(captures=[],rows=[],admission_policy=dict(version=VERSION,reviews={}))
    candidate = optimize_reviewed_nfl(contest,daily,**args,reviewed_projection_evidence=bundle)
    assert any(row['player_id']==pid and row['reason']=='zero_daily_requires_gap_role_review'
               for row in candidate['review']['unresolved'])
