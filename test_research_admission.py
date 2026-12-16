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


def test_candidate_minutes_median_corroborates_without_becoming_workload_estimate():
    expected = vote('a', 29.0, action='comparison')
    minutes_median = dict(vote('b', 31.0, action='comparison'),
                          statistic='overall_median', documented_expectation=False)
    legacy, _ = _review([expected,minutes_median],28,6,opt_in=True,channel='minutes')
    candidate, _ = _review([expected,minutes_median],28,6,opt_in=True,channel='minutes',candidate={})
    assert legacy['estimate'] == 30
    assert candidate['estimate'] == 29
    assert candidate['votes'][1]['role'] == 'corroboration_only'
