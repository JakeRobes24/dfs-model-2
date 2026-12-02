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
