"""Exact scoring-input receipts for offline reproduction, never fresh evidence.

Capture the already matched inputs to score_slate, including the historical
summary and manual inputs. Replay at the original cutoff using the same engine;
do not inject old records into current research or bypass ordinary freshness.
A receipt records the operator's observed inputs, not proof of source truth or
pre-tip collection. The outer execution archive binds artifact hashes.
"""
from datetime import date, datetime
from hashlib import sha256
import json
import math
import numpy as np
import pandas as pd

from slate_execution import CONFIG_BYTES
from slate_import import reconcile_exports
from slate_research import score_slate
from nba_frozen_research import mark_conditional_pool
from nba_reviewed_agreement import ARTIFACT as AGREEMENT_REVIEW_UPLOAD, validate_review_scope
from nba_reviewed_availability import ARTIFACT as AVAILABILITY_UPLOAD, apply_availability, validate_scope as validate_availability_scope

ARTIFACT = 'nba_scoring_inputs.json'
MINUTES_UPLOAD = 'nba_independent_minutes_upload.csv'
POINTS_UPLOAD = 'nba_lineupexperts_upload.csv'
HISTORY_UPLOAD = 'nba_manual_history_upload.csv'
PRELOCK_UPLOAD = 'nba_manual_prelock_upload.csv'
CEILING_UPLOAD = 'nba_ceiling_upload.csv'
NUMERICAL_UPLOADS = (MINUTES_UPLOAD, POINTS_UPLOAD, HISTORY_UPLOAD, PRELOCK_UPLOAD,
                     CEILING_UPLOAD, AGREEMENT_REVIEW_UPLOAD, AVAILABILITY_UPLOAD)
MAX_BYTES = 8 * 1024 * 1024


def agreement_widget_key(slate, contest, daily):
    return f'nba_agreement_{slate}_{sha256(contest).hexdigest()}_{sha256(daily).hexdigest()}'


def agreement_review_widget_key(slate, contest, daily):
    return agreement_widget_key(slate, contest, daily) + '_review'


def agreement_options(policy, points=None, minutes=None, *, agreement_review=None, agreement_schedule=None):
    if policy == 'strict':
        return {}
    if policy != 'agreement':
        raise ValueError('Unknown NBA numerical research policy.')
    options = dict(numerical_policy=policy, agreement_points=points or [], agreement_minutes=minutes or [])
    if agreement_review is not None:
        options.update(agreement_review=agreement_review, agreement_schedule=agreement_schedule or [])
    return options


def _scalar(value):
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.isoformat()
    if isinstance(value, np.generic):
        return _scalar(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        # Do not silently convert invalid infinity into a different input.
        if math.isnan(value):
            return None
        raise ValueError('Infinite values cannot be captured in a scoring receipt.')
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): _scalar(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scalar(v) for v in value]
    raise ValueError('Unsupported scoring receipt value: ' + type(value).__name__)


def _frame(frame):
    if frame is None:
        return None
    if not frame.columns.is_unique:
        raise ValueError('Scoring receipt requires unique input columns.')
    return dict(columns=list(frame.columns),
                rows=[[_scalar(v) for v in row] for row in frame.itertuples(index=False, name=None)])


def _restore_frame(data):
    if data is None:
        return None
    return pd.DataFrame(data['rows'], columns=data['columns'])


def capture_scoring_inputs(contest, daily, slate, as_of, history, notes, points, *,
                           manual_minutes=None, manual_history=None,
                           include_questionable=False, model_revision=None,
                           numerical_policy='strict', agreement_points=None, agreement_minutes=None,
                           agreement_review=None, agreement_schedule=None, reviewed_availability=None):
    stamp = pd.Timestamp(as_of)
    if pd.isna(stamp) or stamp.tzinfo is None:
        raise ValueError('Scoring receipt needs an aware original review cutoff.')
    if type(slate) is not date or type(include_questionable) is not bool:
        raise ValueError('Scoring receipt needs an exact slate and conditional scenario.')
    if agreement_review is not None and numerical_policy == 'agreement':
        validate_review_scope(agreement_review, contest, daily, slate)
    if reviewed_availability is not None:
        validate_availability_scope(reviewed_availability, contest, daily, slate)
    payload = dict(version=1, slate_date=slate.isoformat(), as_of=stamp.isoformat(),
                   contest_sha256=sha256(contest).hexdigest(),
                   daily_sha256=sha256(daily).hexdigest(),
                   policy_sha256=sha256(CONFIG_BYTES).hexdigest(),
                   model_revision=model_revision, include_questionable=include_questionable,
                   history=_frame(history), notes=_scalar(notes), points=_scalar(points),
                   manual_minutes=_frame(manual_minutes), manual_history=_frame(manual_history),
                   scope='offline score reproduction only; source truth and pre-tip timing not certified',
                   **_scalar(agreement_options(numerical_policy, agreement_points, agreement_minutes,
                                               agreement_review=agreement_review,
                                               agreement_schedule=agreement_schedule)))
    if reviewed_availability is not None:
        payload['reviewed_availability'] = _scalar(reviewed_availability)
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, sort_keys=True).encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('Scoring input receipt exceeds 8 MiB.')
    return raw


def replay_scoring_inputs(raw, contest, daily, slate, *, expected_model_revision=None):
    """Run the established scoring engine at the receipt's original review cutoff."""
    if len(raw) > MAX_BYTES:
        raise ValueError('Scoring input receipt exceeds 8 MiB.')
    data = json.loads(raw)
    if (data.get('version'), data.get('contest_sha256'), data.get('daily_sha256'),
            data.get('slate_date'), data.get('policy_sha256')) != (
            1, sha256(contest).hexdigest(), sha256(daily).hexdigest(),
            slate.isoformat(), sha256(CONFIG_BYTES).hexdigest()):
        raise ValueError('Scoring receipt does not match original inputs, slate or policy.')
    if expected_model_revision is not None and data.get('model_revision') != expected_model_revision:
        raise ValueError('Scoring receipt model revision mismatch.')
    stamp = pd.Timestamp(data['as_of'])
    if pd.isna(stamp) or stamp.tzinfo is None or type(data.get('include_questionable')) is not bool:
        raise ValueError('Invalid scoring receipt cutoff or scenario.')
    if data.get('agreement_review') is not None:
        validate_review_scope(data['agreement_review'], contest, daily, slate)
    numerical = agreement_options(data.get('numerical_policy', 'strict'), data.get('agreement_points'),
                                  data.get('agreement_minutes'), agreement_review=data.get('agreement_review'),
                                  agreement_schedule=data.get('agreement_schedule'))
    pool, _, _ = reconcile_exports(contest, daily)
    scored, audit = score_slate(pool, _restore_frame(data['history']), data['notes'],
                               data['points'], stamp,
                               manual_minutes=_restore_frame(data['manual_minutes']),
                               manual_history=_restore_frame(data['manual_history']),
                               **numerical)
    scored = mark_conditional_pool(scored, data['include_questionable'])
    reviewed_availability = data.get('reviewed_availability')
    if reviewed_availability is not None:
        validate_availability_scope(reviewed_availability, contest, daily, slate)
        scored, _ = apply_availability(scored, audit, reviewed_availability, slate, stamp, data['include_questionable'])
    return scored, audit
