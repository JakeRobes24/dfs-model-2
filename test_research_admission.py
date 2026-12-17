"""Controlled cases for separated evidence and NBA joint role-rate review."""
from datetime import timedelta
import json

import pandas as pd
import pytest

from nba_numerical_agreement import _joint_review, _review, review_missing_points
from test_nba_missing_baseline import NOW


def vote(letter, value, *, published=False, action='supersede_daily', channel='expected'):
    return dict(value=value, family=letter, role='estimate', reason='Eligible control',
                published_at=NOW.isoformat(), capture_sha256=letter*64,
                documented_expectation=not published, reviewed_published_projection=published,
                review=dict(agreement_decision=action, projection_lineages=[letter], reviewer='Control',
                    role_and_availability_evidence='Exact role', permitted_access_evidence='Control',
                    basis_evidence=channel, lineage_evidence='Separate model', disagreement_evidence='Reviewed'))


@pytest.mark.parametrize('bad', [None, 'material', 'duplicate', 'unbound', 'unknown'])
def test_compatible_group_reconciles_neutral_forecast_without_blending(bad):
    rows = [vote('a', 34), vote('b', 35), vote('c', 34.5, published=True)]
    decision = dict(basis='expected', voting_ids=['a'*64,'b'*64], reference_ids=['c'*64], reviewer='Control',
                    reason='Exact role', comparability_evidence='Reviewed definitions',role_evidence='Same role')
    if bad == 'material':
        rows[2]['value'] = 45
    if bad == 'duplicate':
        rows[2]['review']['projection_lineages'] = ['a']
    if bad == 'unbound':
        decision['reference_ids'] = []
    if bad == 'unknown':
        rows.append(dict(vote('d', 34.5), documented_expectation=False))
    current, _ = _review(rows, 31.2, 5, opt_in=True, channel='points')
    assert current is None
    candidate, reason = _review(rows, 31.2, 5, opt_in=True, channel='points', candidate={'group':decision})
    if bad:
        assert candidate is None and reason
    else:
        assert candidate['estimate'] == 34.5
        assert candidate['group_reconciliation']['nonvoting'] == {'c'*64:'Near the reviewed group; different statistic'}
        for row in rows:
            row['review']['agreement_decision'] = 'recover_missing_daily'
        missing, _ = review_missing_points(rows, candidate={'group':decision})
        assert missing['estimate'] == 34.5


def test_joint_review_uses_exact_official_role_range_and_original_votes():
    ids = ['0022600001','0022600002','0022600003']
    history = [dict(game_id=game, day=(NOW - timedelta(days=3-index)).date().isoformat(),
                    fetched=NOW.isoformat(), started=True, nba_id='123', minutes=30, fd=fd)
               for index,(game,fd) in enumerate(zip(ids,[27,32,36]))]
    player = pd.Series(dict(prelock_starter='starter', fallback_rate_history_json=json.dumps(history)))
    choices = dict(points=dict(method='reviewed_consensus', estimate=34, votes=[vote('a',33),vote('b',35)]),
                   minutes=dict(method='native_minutes_median', estimate=34, votes=[vote('c',32),vote('d',36)]))
    review = dict(reviewer='Control', reason='Same current role', role_evidence='Starter',production_evidence='Verified boxes',
                  point_ids=['a'*64,'b'*64], minute_ids=['c'*64,'d'*64], official_game_ids=ids)
    result = _joint_review(player, choices, review, NOW)
    assert (result['minutes'], result['points'], result['diagnostic_fd_per_minute']) == (34,34,1)
    assert _joint_review(player, choices, dict(review, official_game_ids=ids[:2]), NOW) is None
    choices['points']['estimate'] = 51
    assert _joint_review(player, choices, review, NOW) is None


def test_candidate_accounts_for_a_competing_group_without_averaging_definitions():
    rows = [vote('a', 34), vote('b', 35), vote('c', 45, published=True), vote('d', 44, published=True)]
    review = dict(basis='expected', voting_ids=['a'*64, 'b'*64], reference_ids=['c'*64, 'd'*64],
                  reviewer='Control', reason='Both original groups reviewed', role_evidence='Same role',
                  comparability_evidence='Expected scores and a separate published definition')
    assert _review(rows, 31.2, 5, opt_in=True, channel='points', candidate={'group': review})[0] is None
    review['reference_resolutions'] = {'c'*64: 'Different availability definition', 'd'*64: 'Different metric'}
    result, _ = _review(rows, 31.2, 5, opt_in=True, channel='points', candidate={'group': review})
    assert result['estimate'] == 34.5
    assert len(result['votes']) == 2


def test_joint_role_uses_separate_paired_expected_reference_without_double_counting():
    player = pd.Series(dict(prelock_starter='starter', fallback_rate_history_json='[]'))
    choices = dict(points=dict(method='reviewed_consensus', estimate=34, votes=[vote('a', 33), vote('b', 35)]),
                   minutes=dict(method='native_minutes_median', estimate=34, votes=[vote('c', 33), vote('d', 35)]))
    review = dict(reviewer='Control', reason='Same official role', role_evidence='Starter',
                  production_evidence='Independent paired control estimate',
                  point_ids=['a'*64, 'b'*64], minute_ids=['c'*64, 'd'*64],
                  rate_witness=dict(points_id='e'*64, minutes_id='e'*64, reviewer='Control',
                                    reason='Separate family', production_evidence='Paired original expectations'))
    originals = dict(points=[vote('e', 34)], minutes=[vote('e', 34)])
    result = _joint_review(player, choices, review, NOW, originals)
    assert (result['points'], result['minutes']) == (34, 34)
    assert set(result['rate_witness']) == {'points', 'minutes'}
    originals['points'][0]['value'] = 41
    assert _joint_review(player, choices, review, NOW, originals) is None


@pytest.mark.parametrize('failure', [None, 'event', 'unknown', 'lineage', 'future', 'source'])
def test_candidate_event_aware_freshness_keeps_original_clocks(failure):
    from nba_numerical_agreement import _recheck_freshness

    published = NOW - timedelta(hours=9)
    target = dict(vote('a', 30), published_at=published.isoformat(), same_slate_freshness_reviewable=True,
                  reason='Stale publication')
    current = dict(vote('b', 31), published_at=(NOW - timedelta(minutes=10)).isoformat())
    checked = NOW - timedelta(minutes=2)
    review = dict(reviewer='Control', reason='Same role and matchup', forecast_id='a'*64, witness_id='b'*64,
                  official_coverage='Current controlled game status', news_coverage='Independent current updates',
                  coverage_gaps='No private beat reporting', role_evidence='Same current role',
                  forecast_definition='Comparable expected FanDuel points',
                  event_disposition='no_unresolved_material_change', checked_at=checked.isoformat())
    latest = None
    if failure == 'event':
        latest = NOW - timedelta(hours=2)
    elif failure == 'unknown':
        target['same_slate_freshness_reviewable'] = False
    elif failure == 'lineage':
        current['projection_lineages'] = ['a']
    elif failure == 'future':
        review['checked_at'] = (NOW + timedelta(minutes=1)).isoformat()
    elif failure == 'source':
        review['witness_id'] = 'c'*64
    _recheck_freshness({'points': [target, current]}, {'freshness': {'points': review}}, NOW, latest)
    assert bool(target.get('event_aware_freshness')) == (failure is None)
    assert target['published_at'] == published.isoformat()


def test_review_scope_accepts_equivalent_clock_spellings_and_rejects_future_or_naive():
    from hashlib import sha256
    from research_admission import bind_policy

    contest, daily = b'original contest', b'original daily'
    scope = dict(contest=contest, daily=daily, slate=NOW.date(), cutoff=NOW.to_pydatetime())
    review = dict(version='admission-v1', reviews={}, slate_date=NOW.date().isoformat(),
                  contest_sha256=sha256(contest).hexdigest(), daily_sha256=sha256(daily).hexdigest(),
                  cutoff=NOW.isoformat().replace('+00:00', 'Z'))
    assert bind_policy('admission-v1', review, **scope)['reviews'] == {}
    earlier = dict(review, cutoff=(NOW - timedelta(minutes=5)).isoformat())
    assert bind_policy('admission-v1', earlier, **scope, live=True)['reviewed_at'] == earlier['cutoff']
    for clock in (NOW.tz_localize(None).isoformat(), (NOW + timedelta(minutes=1)).isoformat()):
        with pytest.raises(ValueError):
            bind_policy('admission-v1', dict(review, cutoff=clock), **scope, live=True)

def test_bounded_nba_workload_honors_independence_and_original_clock():
    row = vote('a', 27, action='bounded_role_review')
    row['gap_review_reparsed'] = True
    row['review'].update(workload_evidence='Reviewed opportunity',daily_conflict_evidence='Separate DAILY decision')
    minutes = dict(vote('b', 30), gap_review_reparsed=True)
    plan = dict(bounded=dict(reviewer='Control', reason='Exact workload',role_evidence='Known current starter',
                             forecast_id='a'*64,workload_id='b'*64))
    player = dict(history_games=3,prelock_starter='starter')
    accepted, _ = _review([row],24,5,opt_in=True,channel='points',player=player,candidate=plan,workload=[minutes])
    assert accepted['weight']==.20 and accepted['workload_witness']['value']==30
    for witness in (dict(minutes, reason='Stale publication'), dict(minutes, gap_review_reparsed=False),
                    dict(minutes, review=dict(minutes['review'], projection_lineages=['a']))):
        assert _review([row],24,5,opt_in=True,channel='points',player=player,candidate=plan,workload=[witness])[0] is None


@pytest.mark.parametrize('sign', [1, -1])
def test_directional_corroboration_is_reviewable_without_becoming_a_vote(sign):
    from nba_numerical_agreement import directional_review

    target = dict(vote('a', 32+sign, published=True, action='bounded_role_review'), gap_review_reparsed=True)
    target['review'].update(workload_evidence='Separate original workload', daily_conflict_evidence='Reviewed DAILY')
    reference = dict(vote('b', 32+sign*7), role='corroboration_only', statistic='overall_median',
                     documented_expectation=False)
    workload = dict(vote('c', 31), gap_review_reparsed=True)
    player = dict(history_games=3, prelock_starter='starter')
    role = dict(reviewer='Control', reason='Exact role review', role_evidence='Current starter',
                forecast_id='a'*64, workload_id='c'*64)
    rows = [target, reference]
    lead = directional_review(rows, 32)
    assert lead['observed_spread']==6 and lead['estimate_spread'] is None
    assert lead['direction']==('above' if sign > 0 else 'below')
    assert directional_review([target, dict(reference, value=32-sign)], 32) is None
    assert _review(rows,32,5,opt_in=True,channel='points',player=player,candidate={'bounded':role},workload=[workload])[0] is None
    role.update(directional_witness_ids=['b'*64], directional_evidence='Both independent originals on same side',
                disagreement_evidence='Median is a nonvoting reference; exact workload supports the estimate.')
    accepted, _ = _review(rows,32,5,opt_in=True,channel='points',player=player,candidate={'bounded':role},workload=[workload])
    assert accepted['votes']==[target] and accepted['estimate']==32+sign and accepted['weight']==.10
    assert accepted['directional_review']['review_band']=='deeper_scrutiny'


def test_candidate_minutes_median_corroborates_without_becoming_workload_estimate():
    expected = vote('a', 29.0, action='comparison')
    minutes_median = dict(vote('b', 31.0, action='comparison'),
                          statistic='overall_median', documented_expectation=False)
    legacy, _ = _review([expected,minutes_median],28,6,opt_in=True,channel='minutes')
    candidate, _ = _review([expected,minutes_median],28,6,opt_in=True,channel='minutes',candidate={})
    assert legacy['estimate'] == 30
    assert candidate['estimate'] == 29
    assert candidate['votes'][1]['role'] == 'corroboration_only'
