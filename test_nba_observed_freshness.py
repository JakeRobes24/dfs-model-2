from datetime import datetime, timedelta
from hashlib import sha256
import json

import pandas as pd
import pytest

from model import optimizer_pool_report
from nba_observed_freshness import ARTIFACT, observed_freshness, scoring_observations
from slate_execution import new_execution, pack, record, unpack
from slate_import import reconcile_exports
from slate_research import DFF, ET, NBA_HOUSE, PROPSIMS, dff_projections, historical_context, match_public, score_slate
from test_nba_csv_pipeline_integration import synthetic_exports

NOW = datetime(2026, 12, 3, 18, 10, tzinfo=ET)
SLATE = NOW.date()
TIP = NOW + timedelta(minutes=50)
POINTS, MINUTES = 37.2, 30
REVISION = 'a' * 40


@pytest.fixture
def inputs():
    contest, daily = synthetic_exports()
    pool, contest_id, _ = reconcile_exports(contest, daily)
    player = pool.iloc[0]
    away, home = player.game.split('@')
    schedule = [dict(awayTeam={'teamTricode': away}, homeTeam={'teamTricode': home},
                     gameTimeUtc=TIP.isoformat(), gameStatus=1)]
    return contest, daily, pool, contest_id, player, schedule


def observation(player, source, metric, value, when, **changes):
    response = dict(url=f'{source}/{SLATE}' if source == NBA_HOUSE else source,
                    sha256=sha256(str(value).encode()).hexdigest(),
                    slate_date=SLATE.isoformat(), retrieved_at=when.isoformat())
    return dict(dict(player=player.fanduel_name, team=player.team, game=player.game, source=source,
                     fanduel_id=player.fanduel_id, numerical_capture=response, **{metric: value}), **changes)


def minutes(player, value=MINUTES, when=NOW, **changes):
    return observation(player, NBA_HOUSE, 'minutes', value, when, published_at=None, **changes)


def review(inputs, notes, points=(), *, previous=None, now=NOW, audit=None, revision=REVISION):
    contest, _, pool, _, _, schedule = inputs
    return observed_freshness(pool, SLATE, contest, now, schedule, notes, points,
                              pd.DataFrame() if audit is None else audit, revision=revision,
                              previous=None if previous is None else json.dumps(previous).encode())


def test_bounded_same_provider_change_survives_checkpoint_and_unchanged_reread(inputs):
    contest, daily, _, contest_id, player, _ = inputs
    first = minutes(player, value=27, when=NOW - timedelta(minutes=15))
    current = minutes(player)
    earlier = review(inputs, [first])
    receipt = review(inputs, [current], previous=earlier)
    row = receipt['rows'][0]
    change = row['last_value_change']
    assert change['previous']['value'] == 27 and change['current']['value'] == 30
    assert change['interval_start'] == '2026-12-03T22:55:00+00:00'
    assert change['interval_end'] == '2026-12-03T23:10:00+00:00'
    assert change['current']['published_at'] is None
    assert change['current']['family'] == 'nba-house'
    assert change['current']['basis'] is None and change['shadow_timing_support']
    assert receipt['use'] == 'shadow_reference_only'
    assert review(inputs, [current], previous=receipt) == receipt

    later = NOW + timedelta(minutes=5)
    unchanged = review(inputs, [minutes(player, when=later)], now=later, previous=receipt)
    assert unchanged['rows'][0]['status'] == 'No visible change'
    assert unchanged['rows'][0]['last_value_change'] == change

    state = new_execution('NBA', SLATE, contest_id, contest, daily, names=['contest.csv', 'daily.csv'],
                          observed_at=NOW.isoformat(), model_version=REVISION)
    raw = json.dumps(unchanged).encode()
    state = record(state, 'independent_research', 'partial', observed_at=later.isoformat(),
                   evidence={ARTIFACT: raw}, detail='Shadow freshness receipt')
    assert unpack(pack(state))[1][ARTIFACT] == raw
    assert review(inputs, [], previous=unchanged, now=later + timedelta(days=1)) == unchanged


@pytest.mark.parametrize('failure', ['old', 'future', 'game_started', 'wrong_slate', 'wrong_identity',
                                    'wrong_url', 'duplicate', 'ambiguous_schedule'])
def test_unverifiable_response_cannot_create_shadow_observation(inputs, failure):
    *_, player, schedule = inputs
    current = minutes(player)
    capture = current['numerical_capture']
    if failure == 'old':
        capture['retrieved_at'] = (NOW - timedelta(hours=7)).isoformat()
    elif failure == 'future':
        capture['retrieved_at'] = (NOW + timedelta(seconds=1)).isoformat()
    elif failure == 'game_started':
        schedule[0].update(gameStatus=2, actualStartTimeUTC=(NOW - timedelta(minutes=10)).isoformat())
    elif failure == 'wrong_slate':
        capture['slate_date'] = '2026-12-02'
    elif failure == 'wrong_identity':
        current['fanduel_id'] = '99999-0000'
    elif failure == 'wrong_url':
        capture['url'] = NBA_HOUSE
    elif failure == 'ambiguous_schedule':
        schedule.append(schedule[0])
    assert review(inputs, [current, current] if failure == 'duplicate' else [current]) is None


def test_scope_role_and_response_content_cannot_fake_visible_change(inputs):
    *_, player, _ = inputs
    first = minutes(player, value=27, when=NOW - timedelta(minutes=10), role='Projected bench')
    receipt = review(inputs, [first])
    current = minutes(player, role='Projected starter')
    revised = review(inputs, [current], previous=receipt, revision='b' * 40)
    assert 'last_value_change' not in revised['rows'][0]
    changed_role = review(inputs, [current], previous=receipt)
    assert changed_role['rows'][0]['status'] == 'Provider assumptions changed'
    assert not changed_role['rows'][0]['shadow_timing_support']
    current = minutes(player, role='Projected bench')
    current['numerical_capture']['sha256'] = first['numerical_capture']['sha256']
    conflicted = review(inputs, [current], previous=receipt)
    assert conflicted['rows'][0]['status'] == 'Conflicting values for the same response'
    assert not conflicted['rows'][0]['shadow_timing_support']


def test_teammate_news_inside_change_interval_is_not_post_news_timing_support(inputs):
    _, _, pool, _, player, _ = inputs
    teammate = pool.loc[pool.team.eq(player.team) & pool.fanduel_id.ne(player.fanduel_id)].iloc[0]
    status_at = NOW - timedelta(minutes=8)
    audit = pd.DataFrame([dict(review='Reviewed', official=True, observed_at=pd.Timestamp(status_at),
                               fanduel_id=teammate.fanduel_id, status='out', starter='')])
    first = review(inputs, [minutes(player, value=27, when=NOW - timedelta(minutes=10))])
    row = review(inputs, [minutes(player)], previous=first, audit=audit)['rows'][0]
    assert row['news_context'] == 'Interval includes reviewed news'
    assert not row['shadow_timing_support']
    after = review(inputs, [minutes(player, value=27, when=NOW - timedelta(minutes=5))])
    row = review(inputs, [minutes(player)], previous=after, audit=audit)['rows'][0]
    assert row['news_context'] == 'Entire interval after reviewed news'
    assert row['shadow_timing_support']


def test_points_keep_publication_and_median_separate_from_shadow_retrieval(inputs):
    *_, player, _ = inputs
    publication = (NOW - timedelta(minutes=25)).isoformat()
    first = observation(player, PROPSIMS, 'points', POINTS, NOW - timedelta(minutes=10),
                        published_at=publication, projection_basis='unconditional',
                        forecast_statistic='overall_median')
    latest = observation(player, PROPSIMS, 'points', POINTS + 2, NOW, published_at=publication,
                         projection_basis='unconditional', forecast_statistic='overall_median')
    initial = review(inputs, [], [first])
    change = review(inputs, [], [latest], previous=initial)['rows'][0]
    assert change['capture']['published_at'] == '2026-12-03T22:45:00+00:00'
    assert change['capture']['forecast_statistic'] == 'overall_median'
    assert change['status'] == 'Observed value change' and not change['shadow_timing_support']


def test_public_response_capture_uses_bytes_and_actual_retrieval_clock(monkeypatch):
    raw = b'''Updated At: Thu, Dec 3, 2026, 6:00 PM ET
      <table><tr><th>FD FP PROJECTED</th></tr><tr class="projections-listing" data-start_date="2026-12-03"
      data-ppg_proj="33" data-name="Fixture Player 0" data-team="ATL" data-opp="BOS"></tr></table>'''

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr('slate_research.datetime', Clock)
    supplied_cutoff = NOW - timedelta(minutes=5)
    wrong_platform = raw.replace(b'FD FP PROJECTED', b'DK FP PROJECTED')
    monkeypatch.setattr('slate_research.fetch', lambda _: wrong_platform)
    with pytest.raises(ValueError, match='FanDuel NBA projection board'):
        dff_projections(SLATE, supplied_cutoff)
    monkeypatch.setattr('slate_research.fetch', lambda _: raw)
    rows, _ = dff_projections(SLATE, supplied_cutoff)
    assert rows[0]['published_at'] == '2026-12-03T18:00:00-05:00'
    assert rows[0]['numerical_capture'] == dict(url=DFF, sha256=sha256(raw).hexdigest(),
                                                slate_date=SLATE.isoformat(), retrieved_at=NOW.isoformat())
    assert not list(scoring_observations(rows))


def test_shadow_data_cannot_supply_missing_publication_or_a_second_vote(inputs):
    _, _, pool, _, player, _ = inputs
    earlier = review(inputs, [minutes(player, value=26, when=NOW - timedelta(minutes=15))])
    live_notes = [minutes(player)]
    current = review(inputs, live_notes, previous=earlier)
    assert current['rows'][0]['shadow_timing_support']
    existing_notes = [{key: value for key, value in live_notes[0].items() if key != 'numerical_capture'}]
    history = historical_context(pool, pd.DataFrame(), [], SLATE)
    baseline, _ = score_slate(pool, history, existing_notes, [], NOW)
    matched = match_public(pool, scoring_observations(live_notes), slate=SLATE)
    assert matched == existing_notes
    current_scores, audit = score_slate(pool, history, matched, [], NOW)
    assert audit.review.tolist() == ['Missing/invalid timestamp']
    pd.testing.assert_frame_equal(baseline, current_scores)
    pd.testing.assert_frame_equal(optimizer_pool_report(baseline), optimizer_pool_report(current_scores))
