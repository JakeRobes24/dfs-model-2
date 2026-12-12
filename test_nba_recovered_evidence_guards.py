"""Regression contracts recovered from the interrupted December 1 Work session."""
from datetime import datetime, timezone

import pandas as pd
import pytest

from evidence import validate_sources
from slate_research import DFF, PROPSIMS, score_slate
from test_provisional_minutes_order import inputs

NOW = datetime(2026, 11, 24, 21, tzinfo=timezone.utc)


def test_manual_minutes_gates_reach_scoring():
    pool, history, _ = inputs()
    frame = pd.DataFrame([
        dict(player='Example Player', source='Propsims', minutes=30,
             observed_at='2026-11-24 20:00'),
        dict(player='Example Player', source=PROPSIMS, minutes=42,
             observed_at='2026-11-24T20:00:00Z', conditional_on_playing=True),
    ])
    checked = validate_sources(frame)
    assert checked.observed_at.isna().tolist() == [True, False]
    assert checked.independent_group.nunique() == 1
    assert not checked.valid_minutes.iloc[1]
    result, _ = score_slate(pool, history, [], [], NOW, manual_minutes=frame)
    assert result.adjusted_minutes.iloc[0] == 26
    assert result.independent_sources.iloc[0] == 0


def test_undated_manual_minutes_leave_baseline_available():
    pool, history, _ = inputs()
    minutes = pd.DataFrame([dict(player='Example Player', source=PROPSIMS, minutes=42)])
    reviewed = validate_sources(minutes)
    assert reviewed.stale_or_undated.tolist() == [True]
    result, _ = score_slate(pool, history, [], [], NOW, manual_minutes=minutes)
    assert result.adjusted_minutes.iloc[0] == 26
    assert result.independent_sources.iloc[0] == 0


def test_publication_time_cannot_be_replaced_by_retrieval():
    pool, history, _ = inputs()
    frame = pd.DataFrame([
        dict(player='Example Player', source='Propsims', minutes=40,
             observed_at='2026-11-24T20:30:00Z', published_at='2026-11-24T12:00:00Z'),
        dict(player='Example Player', source=DFF, minutes=40,
             observed_at='2026-11-24T20:30:00Z', published_at=''),
    ])
    checked = validate_sources(frame)
    again = validate_sources(checked)
    assert again.original_observed_at.tolist() == frame.observed_at.tolist()
    result, _ = score_slate(pool, history, [], [], NOW, manual_minutes=frame)
    assert result.adjusted_minutes.iloc[0] == 26


def test_explicit_conditional_points_cannot_override_unconditional_rows():
    pool, history, _ = inputs()
    common = dict(fanduel_id='100-1', observed_at='2026-11-24T20:00:00Z')
    rows = [dict(common, source=src, points=32., projection_basis='unconditional')
            for src in (PROPSIMS, DFF)]
    rows.append(dict(common, source=PROPSIMS, points=70., projection_basis='conditional'))
    result, _ = score_slate(pool, history, [], rows, NOW)
    assert result.projection_source_count.iloc[0] == 2
    assert result.independent_fd_points.iloc[0] == pytest.approx(32.)
    assert result.adjusted_fd_points.iloc[0] == pytest.approx(.6*31.2 + .4*32.)

@pytest.mark.parametrize('extra,reason', [
    ({'projection_basis':'conditional'}, 'Conditional minutes estimate'),
    ({'conditional_on_playing':True}, 'Conditional minutes estimate'),
    ({'projection_basis':None}, 'Conditional minutes estimate'),
    ({'retrieved_at':'2026-11-24T19:59:00Z'}, 'Retrieved before publication'),
    ({'retrieved_at':'2026-11-24T21:01:00Z'}, 'Retrieved after as-of time'),
    ({'retrieved_at':'2026-11-24 20:30:00'}, 'Invalid retrieval timestamp'),
])
def test_live_minutes_cannot_corroborate_with_invalid_basis_or_retrieval(extra, reason):
    from slate_research import ROTOGRINDERS
    pool, history, note = inputs()
    valid = note(PROPSIMS, 'propsims', 34.)
    invalid = dict(note(ROTOGRINDERS, 'rotogrinders', 34.), **extra)
    result, audit = score_slate(pool, history, [valid, invalid], [], NOW)
    assert result.adjusted_minutes.iloc[0] == 26.
    assert audit.loc[audit.source.eq(ROTOGRINDERS), 'review'].item() == reason


@pytest.mark.parametrize('retrieved', ['2026-11-24T19:59:00Z',
                                       '2026-11-24T21:01:00Z',
                                       '2026-11-24 20:30:00'])
def test_point_consensus_rejects_inconsistent_supplied_retrieval(retrieved):
    pool, history, _ = inputs()
    common = dict(fanduel_id='100-1', observed_at='2026-11-24T20:00:00Z',
                  published_at='2026-11-24T20:00:00Z', points=34.,
                  projection_basis='unconditional')
    rows = [dict(common, source=DFF, retrieved_at='2026-11-24T20:30:00Z'),
            dict(common, source=PROPSIMS, retrieved_at=retrieved)]
    result, _ = score_slate(pool, history, [], rows, NOW)
    assert result.projection_source_count.iloc[0] == 1
    assert result.adjusted_fd_points.iloc[0] == pytest.approx(31.2)


def test_chronologically_valid_minutes_still_corroborate_legacy_rows():
    from slate_research import ROTOGRINDERS
    pool, history, note = inputs()
    valid = dict(note(PROPSIMS, 'propsims', 34.), projection_basis='unconditional',
                 retrieved_at='2026-11-24T20:30:00Z')
    legacy = note(ROTOGRINDERS, 'rotogrinders', 34.)
    result, audit = score_slate(pool, history, [valid, legacy], [], NOW)
    assert result.adjusted_minutes.iloc[0] == 34.
    assert audit.review.eq('Reviewed').all()


def test_manual_minutes_future_retrieval_cannot_supply_second_vote():
    from slate_research import ROTOGRINDERS
    pool, history, _ = inputs()
    common = dict(player='Example Player', minutes=34., observed_at='2026-11-24T20:00:00Z')
    frame = pd.DataFrame([dict(common, source=PROPSIMS),
                          dict(common, source=ROTOGRINDERS, retrieved_at='2026-11-24T21:01:00Z')])
    result, _ = score_slate(pool, history, [], [], NOW, manual_minutes=frame)
    assert result.independent_sources.iloc[0] == 1
    assert result.adjusted_minutes.iloc[0] == 34.
    assert result.minutes_method.iloc[0] == 'single_source_or_disagreement'
