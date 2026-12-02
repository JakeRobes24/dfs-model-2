"""Slate repair contracts spanning import, reviewed scoring and solver eligibility."""
import json
from datetime import datetime, timezone

import pandas as pd
import pytest

from evidence import validate_sources
from model import optimizer_pool_report
from nba_frozen_research import mark_conditional_pool
from slate_research import DFF, PROPSIMS, score_slate
from test_provisional_minutes_order import inputs
from test_everyday_slate import uploads
from slate_import import reconcile_exports


NOW = datetime(2026, 11, 24, 21, tzinfo=timezone.utc)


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
