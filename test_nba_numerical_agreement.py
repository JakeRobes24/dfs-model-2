import json

import pandas as pd
import pytest

from slate_research import DFF, PROPSIMS, ROTOGRINDERS, RW_MINUTES, score_slate
from test_nba_missing_baseline import FETCHED, NOW, PLAYER, PUBLISHED, points
from test_provisional_minutes_order import inputs


def reference(source, value, channel='points', **overrides):
    record = dict(points(source), player='Example Player', team='BOS', game='BOS@ATL',
                  slate_date=NOW.date().isoformat(), forecast_statistic='mean')
    record[channel] = value
    return dict(record, **overrides)


def review(references, *, minutes=(), official=(), strict=False, missing=False):
    pool, history, _ = inputs()
    pool = pool.assign(team='BOS', game='BOS@ATL')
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
