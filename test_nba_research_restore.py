"""Slate repair contracts spanning import, reviewed scoring and solver eligibility."""
import json
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pandas as pd
import pytest

from evidence import validate_sources
from model import optimize, optimizer_pool_report
from nba_frozen_research import combine_history, mark_conditional_pool, restore_research
from slate_research import DFF, LINEUPEXPERTS_TODAY, PROPSIMS, ROTOGRINDERS, RW_MINUTES, score_slate
from test_nba_csv_pipeline_integration import synthetic_exports
from test_provisional_minutes_order import inputs
from test_everyday_slate import uploads
from slate_import import reconcile_exports


NOW = datetime(2026, 11, 24, 21, tzinfo=timezone.utc)


def frozen_packet(pool, contest, daily, review_at, player):
    publication = (review_at - timedelta(hours=1)).isoformat()
    retrieval = (review_at - timedelta(minutes=30)).isoformat()
    return dict(
        contest_sha256=sha256(contest).hexdigest(), daily_sha256=sha256(daily).hexdigest(),
        slate_date=review_at.date().isoformat(),
        full_pool=pool.rename(columns={'fanduel_name': 'player'})[
            ['fanduel_id', 'player', 'team', 'game', 'salary']].to_dict('records'),
        history=[dict(fanduel_id=player.fanduel_id, day=(review_at.date() - timedelta(days=1)).isoformat(),
                      team=player.team, played=True, minutes=30)],
        providers=[dict(player=player.fanduel_name, team=player.team, game=player.game, source=source,
                        points=45, published_at=publication, retrieved_at=retrieval,
                        projection_basis='unconditional') for source in (DFF, PROPSIMS)],
        official=[],
    )


def test_restored_frozen_research_changes_the_selected_roster_until_team_news():
    contest, daily = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, daily)
    target = pool.loc[pool.fanduel_id.eq('99999-1008')].iloc[0]
    teammate = pool.loc[pool.fanduel_id.eq('99999-1012')].iloc[0]
    packet = frozen_packet(pool, contest, daily, NOW, target)

    def review():
        return restore_research(json.dumps(packet).encode(), pool, contest, daily, NOW.date(), NOW)

    history, notes, estimates, full_pool = review()
    assert set(full_pool.fanduel_id) == set(pool.fanduel_id)
    assert history.loc[history.player.eq(target.fanduel_name), 'recent_mpg'].item() == 30

    baseline, _ = score_slate(pool, history, [], [], NOW)
    reviewed, _ = score_slate(pool, history, notes, estimates, NOW)
    player = reviewed.set_index('fanduel_id').loc[target.fanduel_id]
    assert player.adjusted_fd_points == pytest.approx(43.2)
    assert player.blend_status == '60/40 blend applied'
    original = optimize(baseline, number=1)
    blended = optimize(reviewed, number=1)
    assert len(original) == len(blended) == 9
    assert target.fanduel_id not in set(original.fanduel_id)
    assert blended.loc[blended.fanduel_id.eq(target.fanduel_id), 'adjusted_fd_points'].item() == pytest.approx(43.2)

    packet['official'].append(dict(
        fanduel_id=teammate.fanduel_id, official=True, independent_group='nba', status='out',
        observed_at=(NOW - timedelta(minutes=20)).isoformat(), retrieved_at=NOW.isoformat(),
        source='https://ak-static.cms.nba.com/referee/injury/Injury-Report_fixture.pdf',
    ))
    history, notes, estimates, _ = review()
    updated, _ = score_slate(pool, history, notes, estimates, NOW)
    decisions = optimizer_pool_report(updated).set_index('fanduel_id')
    assert decisions.loc[target.fanduel_id, 'adjusted_fd_points'] == pytest.approx(42)
    assert decisions.loc[teammate.fanduel_id, 'solver_decision'] == 'ineligible'
    assert set(optimize(updated, number=1).fanduel_id) == set(original.fanduel_id)


def test_frozen_conditional_minutes_cannot_corroborate_unconditional_minutes():
    contest, daily = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, daily)
    target = pool.iloc[0]
    packet = frozen_packet(pool, contest, daily, NOW, target)
    packet['providers'][1].update(conditional_on_playing=True, paired_minutes=35)
    history, notes, estimates, _ = restore_research(
        json.dumps(packet).encode(), pool, contest, daily, NOW.date(), NOW)
    assert not notes
    assert [row['source'] for row in estimates] == [DFF]
    rotowire = dict(fanduel_id=target.fanduel_id, source=RW_MINUTES, independent_group='rotowire',
                    observed_at=NOW.isoformat(), official=False, status='', starter='', role='', minutes=35)
    reviewed, _ = score_slate(pool, history, [rotowire, *notes], estimates, NOW)
    assert reviewed.set_index('fanduel_id').loc[target.fanduel_id, 'adjusted_minutes'] == 30


def test_frozen_missing_daily_admits_dated_families_and_preserves_identity_and_originals():
    contest, daily = synthetic_exports(missing_daily=True)
    pool, _, _ = reconcile_exports(contest, daily)
    target = pool.loc[pool.fanduel_id.eq('99999-1000')].iloc[0]
    packet = frozen_packet(pool, contest, daily, NOW, target)
    first, second = packet['providers']
    reference = dict(first, source=ROTOGRINDERS, points=90, fallback_basis_attested=False)
    undated = dict(second, points=90)
    del undated['retrieved_at']
    mismatched = dict(first, fanduel_id='99999-1001', points=90)
    packet['providers'] = [reference, undated, mismatched,
                           dict(first, source=ROTOGRINDERS, points=60, paired_minutes=32),
                           dict(second, source=LINEUPEXPERTS_TODAY, points=62, paired_minutes=31)]
    history, notes, estimates, _ = restore_research(json.dumps(packet).encode(), pool, contest, daily, NOW.date(), NOW)
    assert [row['source'] for row in estimates] == [ROTOGRINDERS, LINEUPEXPERTS_TODAY]
    reviewed, _ = score_slate(pool, history, notes, estimates, NOW)
    pd.testing.assert_series_equal(reviewed.projected_fd_points, pool.projected_fd_points)
    player = optimizer_pool_report(reviewed).set_index('fanduel_id').loc[target.fanduel_id]
    assert player.fallback_projection_applied and player.solver_decision == 'selectable'
    assert player.adjusted_fd_points == pytest.approx(61)
    assert target.fanduel_id in set(optimize(reviewed, number=1).fanduel_id)


def test_frozen_workload_history_does_not_replace_official_production_samples():
    live = pd.DataFrame({'player': ['Fixture Player'], 'history_latest': ['2026-11-22'],
                         'history_games': [3], 'recent_mpg': [30],
                         'fallback_rate_history_json': ['[{"game_id": "0022600001"}]']})
    frozen = live.assign(history_latest='2026-11-23', history_games=4, recent_mpg=31,
                         fallback_rate_history_json='[]')
    merged = combine_history(live, frozen)
    assert merged.recent_mpg.item() == 31
    assert merged.fallback_rate_history_json.item() == live.fallback_rate_history_json.item()


def test_timestamp_and_conditional_minutes_gate():
    x = pd.DataFrame([dict(player='Example', source='Propsims', minutes=30,
                           observed_at='2026-11-24 20:00'),
                      dict(player='Example', source=PROPSIMS, minutes=42,
                           observed_at='2026-11-24T20:00:00Z', conditional_on_playing=True)])
    checked = validate_sources(x)
    assert checked.observed_at.isna().tolist() == [True, False]
    assert checked.independent_group.nunique() == 1
    assert not checked.valid_minutes.iloc[1]
    pool, hist, _ = inputs()
    result, _ = score_slate(pool, hist, [], [], NOW, manual_minutes=x)
    assert result.adjusted_minutes.iloc[0] == 26


def test_repeated_news_and_changed_teammate_reach_the_optimizer():
    pool, hist, note = inputs()
    pool = pd.concat([pool, pool.assign(fanduel_id='100-2', fanduel_name='Teammate')]).assign(
        team='BOS', roster_eligibility='PG/UTIL').reset_index(drop=True)
    baseline = dict(note('NBA', 'nba', None), official=True, status='probable',
                    observed_at='2026-11-24T19:00:00Z')
    repeat = dict(baseline, observed_at='2026-11-24T20:30:00Z')
    rows = [dict(fanduel_id='100-1', observed_at='2026-11-24T20:00:00Z',
                 source=src, points=32., projection_basis='unconditional') for src in (PROPSIMS, DFF)]
    rows += [dict(rows[0]), dict(rows[0], points=70, projection_basis='conditional')]
    a, _ = score_slate(pool, hist, [baseline, repeat], rows, NOW)
    assert a.projection_source_count.iloc[0] == 2
    assert optimizer_pool_report(a).adjusted_fd_points.iloc[0] == pytest.approx(.6*31.2 + .4*32)
    assert len(json.loads(a.projection_sources_json.iloc[0])) == 2
    scratch = dict(repeat, fanduel_id='100-2', status='out')
    b, _ = score_slate(pool, hist, [baseline, repeat, scratch], rows, NOW)
    assert b.projection_source_count.iloc[0] == 0
    assert optimizer_pool_report(b).solver_decision.tolist() == ['selectable', 'ineligible']
    changed, _ = score_slate(pool, hist, [baseline, dict(repeat, status='doubtful')], rows, NOW)
    assert optimizer_pool_report(changed).solver_decision.iloc[0] == 'official_doubtful_hold'
    q, _ = score_slate(pool, hist, [baseline, dict(repeat, status='questionable')], rows, NOW)
    assert optimizer_pool_report(mark_conditional_pool(q)).solver_decision.iloc[0] == 'questionable_scenario_hold'
    assert optimizer_pool_report(mark_conditional_pool(q, True)).solver_decision.iloc[0] == 'selectable'


@pytest.mark.parametrize('raw,state,held', [('N/A','missing',False),('broken','malformed',True),
                                             ('000','malformed',True),('$1,234','provided',True)])
def test_salary_disposition_flows_to_solver(raw,state,held):
    contest, daily = uploads()
    contest.loc[0,'Injury Indicator'] = ''
    daily['salary'] = daily.salary.astype(str)
    daily.loc[0,'salary'] = raw
    p, _, _ = reconcile_exports(contest.to_csv(index=False).encode(), daily.to_csv(index=False).encode())
    assert p.daily_salary_state.iloc[0] == state
    scored, _ = score_slate(p, pd.DataFrame(columns=["player"]), [], [], NOW)
    assert (optimizer_pool_report(scored).solver_decision.iloc[0] == 'daily_salary_review') == held


def test_simultaneous_official_conflict_keeps_status_unresolved_and_holds_solver():
    pool, history, note = inputs()
    pool = pool.assign(roster_eligibility='PG/UTIL')
    reports = [dict(note(source, 'nba', None), official=True, status=status)
               for source, status in [('official report', 'available'), ('team', 'doubtful')]]
    scored, _ = score_slate(pool, history, reports, [], NOW)
    assert scored.prelock_status.iloc[0] == ''
    assert 'Conflicting official status' in scored.prelock_change.iloc[0]
    assert optimizer_pool_report(scored).solver_decision.iloc[0] == 'ineligible'
