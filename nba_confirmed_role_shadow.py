"""Freeze starter-role forecasts from a complete, timely lineup observation."""

from collections import defaultdict
from datetime import date, timedelta
import json

import numpy as np
import pandas as pd

from nba_distribution_review import bounded, timestamp
from nba_window_shadow import _capture_day
from role_signal_replay import role_minutes
from slate_import import contest_player_keys, game_code, matchup_key, player_key

VERSION = '2026-11-30-v1'
FROZEN_FIELDS = ('role_shadow_version', 'role_shadow_history_minutes', 'role_shadow_minutes', 'role_shadow_fd')


def _role_note(entries, capture):
    if not isinstance(entries, list):
        raise ValueError('Reviewed evidence must be a list')
    candidates = []
    for note in entries:
        if not isinstance(note, dict):
            raise ValueError('Invalid reviewed evidence')
        role = str(note.get('starter', '')).lower().strip()
        if note.get('official') is not True or role not in ('starter', 'bench'):
            continue
        observed = timestamp(note.get('observed_at'))
        source = str(note.get('source') or '').strip()
        group = str(note.get('independent_group') or '').strip()
        if observed is None or observed > capture or not source or not group:
            raise ValueError('Invalid confirmed-role evidence')
        if observed >= capture - timedelta(hours=6):
            candidates.append((observed, source, group, role))
    if not candidates:
        return None
    latest = max(item[0] for item in candidates)
    recent = [item for item in candidates if item[0] == latest]
    if len(set(recent)) != 1:
        raise ValueError('Ambiguous latest starter evidence')
    return recent[0]


def _lineups(frame, capture):
    by_team = defaultdict(list)
    failed = set()
    for row in frame.itertuples():
        key = row.team, matchup_key(game_code(row.game))
        if row.team not in key[1].split('/'):
            continue
        try:
            note = _role_note(json.loads(row.replay_evidence_json), capture)
        except (ValueError, TypeError):
            failed.add(key)
            continue
        if note is not None and note[3] == 'starter':
            if not _eligible(row) or str(row.prelock_starter).strip().lower() != 'starter':
                failed.add(key)
                continue
            by_team[key].append((row.fanduel_id, note[:3]))
    # Keep just one complete observed lineup with exact common provenance.
    return {key: {pid for pid, _ in notes} for key, notes in by_team.items()
            if key not in failed and len(notes) == 5 and len({batch for _, batch in notes}) == 1}


def _eligible(row):
    return (str(row.eligible).lower() == 'true'
            and str(row.prelock_status).strip().lower() not in
            {'out', 'inactive', 'suspended', 'questionable', 'doubtful'})


def _projection(row, day, starters):
    if not _eligible(row) or starters is None:
        return None
    started = row.fanduel_id in starters
    reviewed_role = str(row.prelock_starter).strip().lower()
    if (reviewed_role == 'starter' and not started) or (reviewed_role == 'bench' and started):
        return None
    if str(row.shadow_hw_slate) != day.isoformat():
        return None
    try:
        rows = json.loads(row.shadow_hw_history_json)
        if not isinstance(rows, list) or len(rows) != 8 or not all(isinstance(r, dict) for r in rows):
            return None
        ids = {str(r.get('nba_id') or '') for r in rows}
        names = contest_player_keys(row.fanduel_name, row.fanduel_id, team=row.team, game=row.game)
        if (len(ids) != 1 or not next(iter(ids)).isdigit()
                or any(r['team'] != row.team or player_key(r['player']) not in names
                       or not (day - timedelta(days=30) <= date.fromisoformat(r['game_date']) < day)
                       or row.team not in game_code(r.get('game')).split('@')
                       or not str(r.get('source') or '').startswith('https://www.nba.com/game/')
                       or not (r.get('historical_role_source') == 'NBA liveData' or
                               str(r.get('historical_role_source') or '').startswith(
                                   'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event='))
                       for r in rows)):
            return None
        minutes = bounded(row.adjusted_minutes, .01, 48)
        points = bounded(row.adjusted_fd_points, 0, 150)
        if minutes is None or points is None or points / minutes > 5:
            return None
        prediction = role_minutes(rows, started)
        if prediction is None:
            return None
        baseline, conditional = prediction
        fd = conditional * points / minutes
        return (baseline, conditional, fd) if bounded(fd, 0, 150) is not None else None
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return None


def freeze_role_shadow(frame):
    """Attach shadow output after capture without changing reviewed projections."""
    day = _capture_day(frame)
    if (day is None or day < date(2026, 11, 30)
            or not {'game', 'prelock_status', 'prelock_starter', 'replay_evidence_json'} <= set(frame)):
        return frame.copy()
    lineups = _lineups(frame, timestamp(frame.replay_captured_at_utc.iloc[0]))
    estimates = [
        _projection(row, day, lineups.get((row.team, matchup_key(game_code(row.game)))))
        or (None, None, None)
        for row in frame.itertuples()
    ]
    out = frame.copy()
    out[FROZEN_FIELDS[0]] = VERSION
    for index, key in enumerate(FROZEN_FIELDS[1:]):
        out[key] = [row[index] for row in estimates]
    return out


def compare_frozen_role_shadow(frame):
    """Reproduce each forecast and grade only verified played common support."""
    columns = ['daily_minutes', 'adjusted_minutes', 'daily_points', 'adjusted_fd_points',
               'actual_minutes', 'actual_points', *FROZEN_FIELDS[1:]]
    required = set(columns) | {'verified_outcome', 'nba_source', FROZEN_FIELDS[0]}
    if not required <= set(frame):
        return pd.DataFrame()
    expected = freeze_role_shadow(frame.drop(columns=list(FROZEN_FIELDS)))
    if not set(FROZEN_FIELDS) <= set(expected):
        return pd.DataFrame()
    numeric = frame[columns].apply(pd.to_numeric, errors='coerce')
    usable = (frame[FROZEN_FIELDS[0]].eq(VERSION) & frame.verified_outcome.eq('played')
              & frame.nba_source.fillna('').astype(str).str.strip().ne('')
              & np.isfinite(numeric).all(axis=1) & numeric.actual_minutes.gt(0))
    for col in FROZEN_FIELDS[1:]:
        usable &= np.isclose(numeric[col], pd.to_numeric(expected[col], errors='coerce'), rtol=1e-9, atol=1e-8)
    if not usable.any():
        return pd.DataFrame()
    rows = numeric.loc[usable]
    methods = {'DAILY': ('daily_minutes', 'daily_points'),
               'Reviewed': ('adjusted_minutes', 'adjusted_fd_points'),
               'Prior eight-game history': ('role_shadow_history_minutes', None),
               'Confirmed role': ('role_shadow_minutes', 'role_shadow_fd')}
    return pd.DataFrame([
        {'Policy': label, 'Matched players': len(rows),
         'Minutes MAE': (rows[m] - rows.actual_minutes).abs().mean(),
         'FD MAE': (rows[fd] - rows.actual_points).abs().mean() if fd else np.nan}
        for label, (m, fd) in methods.items()
    ])
