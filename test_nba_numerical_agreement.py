import json

import pandas as pd
import pytest

from slate_research import DFF, LINEUPEXPERTS_TODAY, PROPSIMS, ROTOGRINDERS, RW_MINUTES, score_slate
from evidence import numerical_forecast_definition
from test_nba_missing_baseline import FETCHED, NOW, PLAYER, PUBLISHED, points
from test_provisional_minutes_order import inputs


def reference(source, value, channel='points', **overrides):
    record = dict(points(source), player='Example Player', team='BOS', game='BOS@ATL',
                  slate_date=NOW.date().isoformat(), forecast_statistic='mean')
    record[channel] = value
    return dict(record, **overrides)


def review(references, *, minutes=(), official=(), strict=False, missing=False, baseline=31.2):
    pool, history, _ = inputs()
    pool = pool.assign(team='BOS', game='BOS@ATL', projected_fd_points=baseline)
    if any(row['fanduel_id'] != PLAYER for row in official):
        pool = pd.concat([pool, pool.assign(fanduel_id='100-2', fanduel_name='Teammate')], ignore_index=True)
    if missing:
        pool = pool.assign(projected_fd_points=float('nan'))
    return score_slate(pool, history, list(official), [], NOW,
                       numerical_policy='strict' if strict else 'agreement',
                       agreement_points=references, agreement_minutes=minutes)[0].iloc[0]


@pytest.mark.parametrize(('high', 'weight'), [(34, .40), (35, .20), (35.01, 0)])
def test_agreement_thresholds_strict_default_and_baseline_comparison(high, weight):
    refs = [reference(DFF, 32), reference(ROTOGRINDERS, high)]
    strict = review(refs, strict=True)
    assert strict.adjusted_fd_points == 31.2 and 'agreement_weight' not in strict
    experimental = review(refs)
    assert experimental.agreement_strict_fd_points == strict.adjusted_fd_points
    assert experimental.agreement_weight == weight
    assert experimental.adjusted_fd_points == pytest.approx((1 - weight) * 31.2 + weight * (32 + high) / 2)


def test_bridge_median_only_corroborates_and_unknown_basis_is_capped():
    source = reference(DFF, 34, fallback_basis_attested=False, forecast_statistic=None)
    median = reference(PROPSIMS, 33, forecast_statistic='overall_median', play_probability=.97)
    row = review([source, median])
    assert row.agreement_weight == .10
    assert row.adjusted_fd_points == pytest.approx(.90 * 31.2 + .10 * 34)
    audit = json.loads(row.agreement_evidence_json)['lanes']['points'][0]
    assert audit['estimate'] == 34
    assert {entry['role'] for entry in audit['votes']} == {'estimate', 'corroboration_only'}
    assert review([source, dict(median, play_probability=.94)]).agreement_weight == 0
    assert review([source, dict(median, projection_basis='conditional')]).agreement_weight == 0


def test_capture_provenance_must_bind_source_and_publisher_clock():
    trusted = dict(url=ROTOGRINDERS, sha256='a' * 64, published_at=PUBLISHED, retrieved_at=FETCHED,
                   slate_date=NOW.date().isoformat())
    first = reference(DFF, 32)
    second = reference(ROTOGRINDERS, 33, retrieved_at=None, numerical_capture=trusted)
    assert review([first, second]).agreement_weight == .40
    for overrides in [dict(url=DFF), dict(sha256='expired'), dict(published_at=FETCHED)]:
        untrusted = dict(second, numerical_capture=dict(trusted, **overrides))
        assert review([first, untrusted]).agreement_weight == 0


@pytest.mark.parametrize('overrides', [dict(team='ATL'), dict(slate_date='2026-11-25'), dict(retrieved_at=None),
    dict(published_at=None), dict(published_at='2026-11-24T13:00:00Z'), dict(published_at='2026-11-24T22:00:00Z'),
    dict(retrieved_at='2026-11-24T20:14:00Z'), dict(retrieved_at='2026-11-24T22:01:00Z'),
    dict(projection_basis='conditional'), dict(evidence_status='unreliable'), dict(source=DFF)])
def test_existing_source_time_basis_and_identity_safeguards(overrides):
    refs = [reference(DFF, 32), dict(reference(ROTOGRINDERS, 33), **overrides)]
    assert review(refs).agreement_weight == 0


def test_minutes_blend_is_one_lane_and_missing_daily_never_uses_experiment():
    forecasts = [reference(DFF, 32), reference(ROTOGRINDERS, 33)]
    minutes = [reference(RW_MINUTES, 28, 'minutes'), reference(ROTOGRINDERS, 30, 'minutes')]
    row = review(forecasts, minutes=minutes)
    assert row.agreement_channel == 'minutes'
    assert row.adjusted_minutes == pytest.approx(.6 * 26 + .4 * 29)
    assert row.adjusted_fd_points == pytest.approx(row.adjusted_minutes * 31.2 / 26)
    assert review(forecasts, minutes=minutes, missing=True).agreement_weight == 0


@pytest.mark.parametrize(('status', 'starter', 'player_id'), [
    ('out', '', PLAYER), ('questionable', '', PLAYER), ('out', '', '100-2'), ('', 'starter', '100-2'),
])
def test_authoritative_late_team_news_cuts_off_older_votes(status, starter, player_id):
    refs = [reference(DFF, 32), reference(ROTOGRINDERS, 33)]
    _, _, note = inputs()
    change = dict(note('NBA', 'nba', None), fanduel_id=player_id, official=True,
                  observed_at='2026-11-24T20:30:00Z', status=status, starter=starter)
    row = review(refs, official=[change])
    assert row.agreement_weight == 0
    audit = json.loads(row.agreement_evidence_json)['observations']['points']
    assert all(entry['reason'] == 'Predates reviewed player or team change' for entry in audit)


def documented(source, value, family, digest, action, *, channel='points', lineage=None):
    capture = dict(url=source, sha256=digest * 64, retrieved_at=FETCHED, slate_date=NOW.date().isoformat())
    detail = dict(agreement_decision=action, reviewer='Control reviewer',
                  projection_lineages=[lineage or family],
                  disagreement_evidence='Comparable current role forecast, different basis for the original DAILY.',
                  permitted_access_evidence='Original control media', basis_evidence='Compatible mean',
                  lineage_evidence='Distinct controlled providers',
                  role_and_availability_evidence='Verified unchanged current role in control.')
    return reference(source, value, channel, numerical_capture=capture, registered_review=detail,
                     registered_review_family=family)


def test_reviewed_strong_consensus_can_replace_a_materially_different_baseline():
    original = [documented(DFF, 44, 'daily-fantasy-fuel', 'a', 'supersede_daily'),
                documented(ROTOGRINDERS, 45, 'rotogrinders', 'b', 'supersede_daily')]
    scored = review(original)
    assert scored.adjusted_fd_points == 44.5 and scored.agreement_strict_fd_points == 31.2
    assert scored.projected_fd_points == 31.2
    assert review(original, strict=True).adjusted_fd_points == 31.2
    assert not review(original, missing=True).agreement_weight
    repeated = dict(original[1], registered_review={**original[1]['registered_review'],
                                                    'projection_lineages': ['daily-fantasy-fuel']})
    assert review([original[0], repeated]).adjusted_fd_points == 31.2


@pytest.mark.parametrize(('high', 'decision', 'adjusted'), [(35.5, 'review_disagreement', True),
    (36.01, 'review_disagreement', False), (36.01, 'review_deeper_disagreement', True)])
def test_explicit_fractional_disagreement_resolves_only_in_its_documented_band(high, decision, adjusted):
    refs = [documented(DFF, 32, 'daily-fantasy-fuel', 'a', decision),
            documented(ROTOGRINDERS, high, 'rotogrinders', 'b', decision)]
    assert review(refs).agreement_weight == (.20 if adjusted else 0)


def test_published_projections_can_supersede_daily_without_becoming_means():
    refs = [documented(DFF, 44, 'daily-fantasy-fuel', 'a', 'supersede_daily'),
            documented(ROTOGRINDERS, 45, 'rotogrinders', 'b', 'supersede_daily')]
    for row in refs:
        row.update(forecast_statistic='published_fd_projection', projection_basis='undocumented')
        row['registered_review'].update(comparability_evidence='Same FanDuel scoring and game',
                                        workload_evidence='Exact controlled rotation and availability')
    scored = review(refs)
    assert scored.adjusted_fd_points == 44.5 and scored.projected_fd_points == 31.2
    assert 'published FD projections' in scored.projection_method
    votes = json.loads(scored.agreement_evidence_json)['lanes']['points'][0]['votes']
    assert all(vote['statistic'] == 'published_fd_projection' and not vote['documented_expectation'] for vote in votes)
    for changes in (dict(points=47), dict(conditional_on_playing=True), dict(forecast_statistic='overall_median')):
        assert review([refs[0], dict(refs[1], **changes)]).agreement_weight == 0
    assert review(refs, strict=True).adjusted_fd_points == 31.2
    assert not review(refs, missing=True).agreement_weight


@pytest.mark.parametrize(('other', 'decision', 'estimate'), [
    (27.5, 'review_disagreement', 25.75), (30, 'review_deeper_disagreement', 27),
])
@pytest.mark.parametrize('published', [False, True])
def test_source_spread_review_and_material_daily_findings_compose(other, decision, estimate, published):
    refs = [documented(DFF, 24, 'daily-fantasy-fuel', 'a', decision),
            documented(ROTOGRINDERS, other, 'rotogrinders', 'b', decision)]
    if published:
        for row in refs:
            row.update(forecast_statistic='published_fd_projection', projection_basis='undocumented')
            row['registered_review'].update(comparability_evidence='Same FanDuel scoring and game',
                                            workload_evidence='Exact controlled minutes and availability')
    assert review(refs, baseline=10).adjusted_fd_points == 10
    refs[0]['registered_review']['daily_conflict_evidence'] = 'Verified increase in this player’s rotation.'
    assert review(refs, baseline=10).adjusted_fd_points == 10
    refs[1]['registered_review']['daily_conflict_evidence'] = 'Separate record confirms the original workload lagged.'
    result = review(refs, baseline=10)
    assert result.adjusted_fd_points == estimate and result.projected_fd_points == 10
    assert result.agreement_strict_fd_points == 10 and result.agreement_weight == 1
    assert ('published FD projections' if published else 'expected FD points') in result.projection_method
    assert review(refs, baseline=10, strict=True).adjusted_fd_points == 10
    refs[1]['registered_review']['agreement_decision'] = 'supersede_daily'
    assert review(refs, baseline=10).adjusted_fd_points == 10


def test_all_agreement_lanes_collapse_alias_lineage_and_raw_capture_copies():
    first = reference(DFF, 32, projection_lineages=['Fantasy Points Data Suite'])
    mirror = reference(ROTOGRINDERS, 32, projection_lineages=['FantasyPoints'])
    third = reference(LINEUPEXPERTS_TODAY, 34)
    assert review([first, mirror]).agreement_weight == 0
    audited = review([first, mirror, third])
    assert audited.adjusted_fd_points == pytest.approx(.6 * 31.2 + .4 * 33)
    assert len(json.loads(audited.agreement_evidence_json)['lanes']['points'][0]['votes']) == 2
    conflict = review([first, dict(mirror, points=33), third])
    assert conflict.agreement_weight == 0 and 'share an upstream' in conflict.agreement_reason
    daily_derivative = dict(mirror, projection_lineages=['numberFire'])
    assert review([daily_derivative, third]).agreement_weight == 0

    one = documented(RW_MINUTES, 30, 'rotowire', 'a', 'bounded_agreement', channel='minutes')
    other = documented(ROTOGRINDERS, 30, 'rotogrinders', 'a', 'bounded_agreement', channel='minutes')
    assert review([], minutes=[one, other]).agreement_weight == 0


def test_mixed_published_projection_and_expected_mean_do_not_form_a_replacement():
    first = documented(DFF, 44, 'daily-fantasy-fuel', 'a', 'supersede_daily')
    first.update(forecast_statistic='published_fd_projection', projection_basis='undocumented')
    first['registered_review'].update(comparability_evidence='Same game', workload_evidence='Current role')
    second = documented(ROTOGRINDERS, 45, 'rotogrinders', 'b', 'supersede_daily')
    result = review([first, second])
    assert result.adjusted_fd_points == 31.2
    assert 'separate consensus' in result.agreement_reason


def test_reviewed_missing_daily_needs_independent_current_workload_before_recovery():
    refs = [documented(DFF, 24, 'daily-fantasy-fuel', 'a', 'recover_missing_daily'),
            documented(ROTOGRINDERS, 25, 'rotogrinders', 'b', 'recover_missing_daily')]
    workload = [documented(RW_MINUTES, 29, 'rotowire', 'c', 'bounded_agreement', channel='minutes'),
                documented(ROTOGRINDERS, 31, 'rotogrinders', 'd', 'bounded_agreement', channel='minutes')]
    for permits in ([], workload[:1]):
        assert pd.isna(review(refs, minutes=permits, missing=True).adjusted_fd_points)
    unverified = dict(workload[1], published_at='2026-11-24T13:00:00Z')
    assert pd.isna(review(refs, minutes=[workload[0], unverified], missing=True).adjusted_fd_points)
    strict = review(refs, minutes=workload, missing=True, strict=True)
    assert pd.isna(strict.adjusted_fd_points)
    recovered = review(refs, minutes=workload, missing=True)
    assert recovered.adjusted_fd_points == 24.5 and recovered.adjusted_minutes == 30
    assert recovered.fallback_projection_applied and recovered.fallback_method == 'reviewed_expected_mean'
    assert pd.isna(recovered.agreement_strict_fd_points) and pd.isna(recovered.projected_fd_points)


@pytest.mark.parametrize(('metric','statistic','basis','kind','conditional'), [
    ('points', 'mean', 'unconditional', 'expected_mean', False),
    ('projection_fd', 'Published FD Projection', 'undocumented', 'published_projection', False),
    ('points', 'mean', 'conditional on playing', 'conditional_projection', True),
    ('points', 'conditional_median', 'unconditional', 'median', True),
    ('fd_p85', 'percentile', 'conditional on playing', 'ceiling', True),
    ('minutes', None, None, 'projected_minutes', False),
    ('targets', 'expected_value', None, 'workload_or_component', False),
])
def test_common_forecast_normalization_preserves_provider_definition(metric, statistic, basis, kind, conditional):
    value = numerical_forecast_definition(metric, statistic, basis)
    assert (value['kind'], value['statistic'], value['availability_basis'], value['conditional_on_playing']) == (
        kind, statistic, basis, conditional)


def test_explicit_expected_fd_label_is_a_mean_without_requiring_operator_relabeling():
    refs = [reference(DFF, 32, forecast_statistic='expected_fd_points'), reference(ROTOGRINDERS, 34)]
    row = review(refs)
    assert row.agreement_weight == .40
    assert row.adjusted_fd_points == pytest.approx(.60 * 31.2 + .40 * 33)
    assert review([dict(refs[0], conditional_on_playing=True), refs[1]]).agreement_weight == 0


def test_bound_capture_clocks_reach_strict_consensus_without_using_retrieval_as_publication():
    from slate_research import points_consensus

    first = reference(DFF, 32)
    second = reference(ROTOGRINDERS, 34, published_at=None, retrieved_at=None,
                       numerical_capture=dict(url=ROTOGRINDERS, sha256='a' * 64, published_at=PUBLISHED,
                                              retrieved_at=FETCHED, slate_date=NOW.date().isoformat()))
    assert points_consensus([first, second], [], NOW).loc[PLAYER, 'source_count'] == 2
    for incompatible in (dict(published_at=None), dict(url=DFF), dict(retrieved_at='2026-11-25T22:01:00Z')):
        bad = dict(second, numerical_capture=dict(second['numerical_capture'], **incompatible))
        assert points_consensus([first, bad], [], NOW).loc[PLAYER, 'source_count'] == 1
    assert points_consensus([first, dict(second, published_at=FETCHED)], [], NOW).loc[PLAYER, 'source_count'] == 1


def test_new_evidence_scores_after_official_clearance_restores_daily():
    pool, history, note = inputs()
    pool = pool.assign(team='BOS', game='BOS@ATL', injury_flag='O')
    official = dict(note('NBA', 'nba', None), official=True, status='available')
    refs = [reference(DFF, 32), reference(ROTOGRINDERS, 34)]
    strict, _ = score_slate(pool, history, [official], [], NOW)
    experimental, _ = score_slate(pool, history, [official], [], NOW,
                                  numerical_policy='agreement', agreement_points=refs)
    assert strict.iloc[0].minutes_method == 'official_available_baseline'
    assert experimental.iloc[0].agreement_strict_fd_points == pytest.approx(31.2)
    assert experimental.iloc[0].adjusted_fd_points == pytest.approx(.60 * 31.2 + .40 * 33)
    newer = dict(official, observed_at='2026-11-24T20:30:00Z')
    pending, _ = score_slate(pool, history, [newer], [], NOW,
                             numerical_policy='agreement', agreement_points=refs)
    assert pending.iloc[0].agreement_weight == 0
