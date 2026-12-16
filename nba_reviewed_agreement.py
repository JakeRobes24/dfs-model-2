"""Operator-reviewed observations for the optional NBA numerical agreement lane."""
from hashlib import sha256

import pandas as pd

from nba_observed_freshness import _game_windows
from nba_registered_provider import normalize_reviewed_rows
from nba_snapshot_windows import merge_history, snapshot_windows, stamp, verified_bytes
from slate_import import matchup_key


ARTIFACT = 'nba_numerical_agreement_review_upload.json'


def review_scope(contest, daily, slate):
    return dict(version=1, slate_date=slate.isoformat(), contest_sha256=sha256(contest).hexdigest(),
                daily_sha256=sha256(daily).hexdigest())


def validate_review_scope(packet, contest, daily, slate):
    if not isinstance(packet, dict) or any(
            packet.get(key) != value for key, value in review_scope(contest, daily, slate).items()):
        raise ValueError('Numerical review does not match the original contest, DAILY or slate.')


def prepare_reviewed_agreement(packet, pool, slate, as_of, schedule):
    """Validate actual source bytes and independently measured observation clocks."""
    if not isinstance(packet, dict) or packet.get('version') != 1 or packet.get('slate_date') != slate.isoformat():
        raise ValueError('Numerical review requires the exact slate and a supported packet.')
    rows = packet.get('rows')
    events = packet.get('snapshot_history', [])
    payloads = packet.get('capture_payloads', {})
    if (not isinstance(rows, list) or not isinstance(events, list) or not isinstance(payloads, dict)
            or any(not isinstance(row, dict) for row in (*rows, *events))):
        raise ValueError('Invalid numerical review records or capture history.')

    def hydrate(row):
        capture = row.get('numerical_capture', row.get('capture', {}))
        if isinstance(capture, dict) and 'payload_b64' not in capture and capture.get('sha256') in payloads:
            return dict(capture, payload_b64=payloads[capture['sha256']])
        return capture

    cutoff = pd.Timestamp(as_of)
    if cutoff.tzinfo is None:
        raise ValueError('Numerical review requires an aware cutoff.')
    tips = _game_windows(schedule, slate)
    accepted, audit, history_events = [], [], []
    columns = ['provider', 'metric', 'fanduel_id', 'value', 'status', 'family']
    for raw in rows:
        row = dict(raw, numerical_capture=hydrate(raw))
        if isinstance(raw.get('corroborating_capture'), dict):
            row['corroborating_capture'] = hydrate({'numerical_capture': raw['corroborating_capture']})
        review, capture = row.get('review'), row['numerical_capture']
        metric = row.get('metric')
        tip = tips.get(matchup_key(row.get('game', '')))
        reason = None
        if metric not in {'points', 'minutes'}:
            reason = 'Incompatible metric for numerical agreement'
        elif tip is None or tip <= cutoff:
            reason = 'Game has started or its lock could not be verified'
        elif not isinstance(review, dict) or not all(isinstance(review.get(key), str) and review[key].strip()
                                                    for key in ('role_and_availability_evidence',
                                                                'permitted_access_evidence')):
            reason = 'Missing role, availability or permitted access review'
        elif not isinstance(capture, dict):
            reason = 'Invalid original response metadata'
        elif capture.get('published_at') not in (None, '', row.get('published_at')):
            reason = 'Contradictory publisher clock in original capture'
        elif row.get('published_at') in (None, '') and not str(review.get('cache_and_update_evidence') or '').strip():
            reason = 'Undated evidence requires documented freshness and cache review'
        if reason:
            values = {key: row.get(key) for key in columns}
            audit.append(dict(values, status=reason))
        else:
            accepted.append(row)

    for event in events:
        capture = hydrate(event)
        if verified_bytes(capture, slate, cutoff):
            history_events.append(dict(event, capture=capture))
    history = merge_history([], history_events, slate, cutoff)
    windows = snapshot_windows(history, history, pool, slate, cutoff)
    clockless = {}
    for observation in windows:
        if not observation['review_eligible']:
            continue
        key = (observation['provider'], observation['metric'], observation['fanduel_id'],
               observation['source'], observation['current_sha256'],
               str(pd.Timestamp(observation['last_seen'])))
        clockless[key] = observation

    # Retrieval spelling can differ between the frozen response and parsed window.
    matched = {}
    for row in accepted:
        capture = row['numerical_capture']
        if row.get('published_at') not in (None, ''):
            continue
        raw_key = (row.get('provider'), row.get('metric'), row.get('fanduel_id'), row.get('source'),
                   str(capture.get('sha256')), str(capture.get('retrieved_at')))
        key = (*raw_key[:-1], str(stamp(capture.get('retrieved_at'))))
        observation = clockless.get(key)
        if observation is not None and observation['value'] == row.get('value'):
            matched[raw_key] = observation

    from nba_retrieval_review import retrieval_workload
    retrieval_notes, ordinary, cache = [], [], {}
    for row in accepted:
        if row['review'].get('agreement_decision') != 'retrieval_role_review':
            ordinary.append(row)
            continue
        try:
            retrieval_notes.append(retrieval_workload(row,pool,slate,cutoff,parsed_cache=cache))
            reason = 'Validated retrieval-only workload reference; unknown publication'
        except (ValueError, KeyError, TypeError) as exc:
            reason = str(exc)
        audit.append(dict({key:row.get(key) for key in columns},status=reason))
    policy = packet.get('admission_policy')
    from research_admission import load_policy

    plans = load_policy(policy)
    freshness = {pid: review.get('freshness') for pid, review in (plans or {}).items()}
    notes, points, _, reviewed = normalize_reviewed_rows(
        ordinary, pool, slate, cutoff, snapshot_windows=windows, agreement_clockless=matched, agreement_schedule=schedule,
        admission_candidate=policy is not None, admission_freshness=freshness)
    return notes + retrieval_notes, points, [*audit, *reviewed.to_dict('records')]
