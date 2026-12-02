"""Grade frozen NBA component forecasts against official final outcomes."""

import argparse
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from statistics import mean

import numpy as np
import pandas as pd

from nba_distribution_review import bounded, timestamp
from nba_season_component_core import WEIGHTS
from slate_import import game_code, matchup_key, reconcile_exports, team_code
from slate_research import ET

ARTIFACT = 'nba_position_component_shadow.json'
SCHEMA = 'nba-position-component-grade-v1'
FD_FIELDS = ('daily_points', 'reviewed_points', 'shadow_component_conditional_fd')
MINUTE_FIELDS = ('daily_minutes', 'reviewed_minutes', 'shadow_component_minutes')


def _key(game):
    return matchup_key(game_code(game))


def _observation(values):
    return {'n': len(values), 'mae': mean(map(abs, values)) if values else None,
            'bias': mean(values) if values else None}


def _errors(rows, field):
    return {model: _observation([row[field][model] for row in rows if model in row[field]])
            for model in sorted({model for row in rows for model in row[field]})}


def _validate_receipt(receipt, contest_raw, daily_raw):
    pool, contest, _ = reconcile_exports(contest_raw, daily_raw)
    if (receipt.get('version') != 1 or receipt.get('contest_id') != str(contest)
            or receipt.get('contest_sha256') != sha256(contest_raw).hexdigest()
            or receipt.get('daily_sha256') != sha256(daily_raw).hexdigest()
            or not re.fullmatch('[0-9a-f]{64}', receipt.get('policy_sha256') or '')
            or not re.fullmatch('[0-9a-f]{40}', receipt.get('model_revision') or '')
            or receipt.get('scenario') not in {'standard', 'questionable_active'}):
        raise ValueError('Component receipt must match the original uploads and recorded policy')
    day = date.fromisoformat(receipt['slate_date'])
    captured, cutoff = map(timestamp, (receipt['captured_at'], receipt['scoring_as_of']))
    tips = {_key(game): timestamp(value) for game, value in receipt['tips'].items()}
    if (set(tips) != set(pool.game.map(_key)) or len(tips) != len(receipt['tips'])
            or not all(tips.values()) or captured is None or cutoff is None or cutoff > captured
            or any(tip.tz_convert(ET).date() != day or captured >= tip for tip in tips.values())):
        raise ValueError('Component receipt must contain simultaneous forecasts before verified tips')
    raw_inputs = receipt['scoring_inputs_json'].encode()
    inputs = json.loads(raw_inputs)
    shared = ('slate_date', 'contest_sha256', 'daily_sha256', 'policy_sha256', 'model_revision')
    if (sha256(raw_inputs).hexdigest() != receipt['scoring_inputs_sha256']
            or any(inputs.get(key) != receipt[key] for key in shared)
            or timestamp(inputs.get('as_of')) != cutoff
            or inputs.get('include_questionable') is not (receipt['scenario'] == 'questionable_active')):
        raise ValueError('Component receipt scoring inputs differ from its recorded comparators')
    records = pd.DataFrame(receipt['forecasts'])
    required = {'fanduel_id', 'team', 'game', 'eligible', 'shadow_component_version',
                'shadow_component_scenario', 'shadow_component_captured_at', 'shadow_component_tip',
                'shadow_component_support', 'shadow_component_minutes_basis',
                *FD_FIELDS, *MINUTE_FIELDS}
    if (not required <= set(records) or not records.fanduel_id.is_unique
            or set(records.fanduel_id) != set(pool.fanduel_id)):
        raise ValueError('Component receipt must preserve every original contest ID once')
    frozen = records.set_index('fanduel_id')
    original = pool.set_index('fanduel_id').loc[frozen.index]
    if (not frozen.team.map(team_code).eq(original.team).all()
            or not frozen.game.map(_key).eq(original.game.map(_key)).all()
            or not frozen.eligible.map(lambda v: isinstance(v, (bool, np.bool_))).all()):
        raise ValueError('Component receipt contains a conflicting identity or eligibility flag')
    if (not frozen.shadow_component_captured_at.map(timestamp).eq(captured).all()
            or not frozen.shadow_component_tip.map(timestamp).eq(frozen.game.map(_key).map(tips)).all()
            or not frozen.shadow_component_scenario.eq(receipt['scenario']).all()):
        raise ValueError('Each shadow forecast must use the same frozen review and scenario')
    for archived, field in [('daily_points', 'projected_fd_points'), ('daily_minutes', 'projected_minutes')]:
        values = pd.to_numeric(frozen[archived], errors='coerce')
        if not np.allclose(values.to_numpy(dtype=float, na_value=np.nan),
                           original[field].to_numpy(dtype=float, na_value=np.nan),
                           rtol=0, atol=1e-8, equal_nan=True):
            raise ValueError('Component receipt differs from the reconciled original DAILY')
    return frozen


def _validate_actuals(actuals, frozen, day):
    required = {'fanduel_id', 'team', 'game', 'outcome', 'nba_source', 'actual_comparison',
                'nba_actual_minutes', 'nba_fd_points'}
    if not required <= set(actuals) or not actuals.fanduel_id.is_unique:
        raise ValueError('Require unique reviewed NBA outcomes')
    if (not set(actuals.fanduel_id) <= set(frozen.index)
            or ('slate_date' in actuals and not actuals.slate_date.astype(str).eq(day).all())):
        raise ValueError('Outcome belongs to a different contest or date')
    observed = actuals.set_index('fanduel_id')
    selected = frozen.loc[observed.index]
    if (not observed.team.map(team_code).eq(selected.team.map(team_code)).all()
            or not observed.game.map(_key).eq(selected.game.map(_key)).all()):
        raise ValueError('Outcome team or game differs from the original contest')
    return observed


def _component_errors(forecasts, actual, forecast_minutes, actual_minutes):
    errors, rates = {}, {}
    for key in WEIGHTS:
        source = 'reboundsTotal' if key == 'rebounds' else key
        expected = bounded(forecasts.get(key), 0, 200)
        observed = bounded(actual.get('nba_' + source), 0, 200)
        if expected is not None and observed is not None:
            errors[key] = expected - observed
            rates[key] = expected / forecast_minutes - observed / actual_minutes
    return errors, rates


def _positive(value, high):
    value = bounded(value, 0, high)
    return value if value and value > 0 else None


def _label(value):
    return value if isinstance(value, str) else ''


def grade_component_shadow(receipt_raw, contest_raw, daily_raw, actuals):
    """Keep all IDs and evaluate conditional FD on the same played support.

    Supply the existing reviewed slate_results table. Hashes bind the original
    inputs and receipt, while independent authentication of capture is separate.
    """
    receipt = json.loads(receipt_raw)
    frozen = _validate_receipt(receipt, contest_raw, daily_raw)
    observed = _validate_actuals(actuals, frozen, receipt['slate_date'])
    players = []
    for pid, forecast in frozen.iterrows():
        actual = observed.loc[pid] if pid in observed.index else {}
        source = _label(actual.get('nba_source'))
        status = (_label(actual.get('outcome'))
                  if source.strip() and _label(actual.get('actual_comparison')) != 'Differs' else None)
        points = bounded(actual.get('nba_fd_points'), -150, 300)
        minutes = _positive(actual.get('nba_actual_minutes'), 98)
        if status == 'Played' and (points is None or minutes is None):
            status = None
        played = status == 'Played'
        probability = bounded(forecast.get('shadow_component_p_play'), 0, 1)
        conditional = bounded(forecast[FD_FIELDS[-1]], -150, 150)
        unconditional = bounded(forecast.get('shadow_component_unconditional_fd'), -150, 150)
        workload = [_positive(forecast[field], 98) for field in MINUTE_FIELDS]
        if workload[-1] is not None and (forecast['shadow_component_minutes_basis'] != 'conditional_on_playing'
                                        or workload[-1] != workload[1]):
            raise ValueError('Shadow minutes must be the same conditional workload as the reviewed forecast')
        if conditional is not None:
            components = json.loads(forecast.get('shadow_component_components_json') or '{}')
            rate = bounded(forecast.get('shadow_component_rate_fd'), -150, 150)
            if (forecast['shadow_component_support'] != 'supported' or workload[-1] is None or rate is None
                    or not all(bounded(components.get(key), 0, 200) is not None for key in WEIGHTS)
                    or not np.isclose(rate * workload[-1], conditional, rtol=0, atol=1e-8)
                    or not np.isclose(sum(components[key] * weight for key, weight in WEIGHTS.items()),
                                      conditional, rtol=0, atol=1e-8)):
                raise ValueError('Shadow rate, workload and frozen FD are inconsistent')
        if probability is not None:
            notes = json.loads(forecast['shadow_component_inputs_json']).get('availability') or {}
            published = timestamp(notes.get('published_at'))
            retrieved = timestamp(notes.get('retrieved_at'))
            captured = timestamp(forecast['shadow_component_captured_at'])
            recorded_probability = bounded(notes.get('p_play'), 0, 1)
            if (notes.get('p_play_basis') != 'unconditional_play_probability'
                    or notes.get('scenario') != receipt['scenario']
                    or recorded_probability is None
                    or not np.isclose(probability, recorded_probability, rtol=0, atol=1e-12)
                    or not _label(notes.get('source')).strip() or published is None or retrieved is None
                    or not captured - pd.Timedelta(hours=6) <= published <= retrieved <= captured):
                raise ValueError('Play probability lacks matching frozen source evidence')
        expected_unconditional = probability * conditional if probability is not None and conditional is not None else None
        if ((unconditional is None) != (expected_unconditional is None)
                or (unconditional is not None and not np.isclose(unconditional, expected_unconditional,
                                                               rtol=0, atol=1e-8))):
            raise ValueError('Unconditional component forecast must apply play probability once')
        known = status in {'Played', 'Did not play'}
        decision = _label(forecast.get('solver_decision'))
        p = {'id': pid, 'eligible': bool(forecast.eligible),
             'selectable': decision == 'selectable' if decision else bool(forecast.eligible),
             'solver_decision': decision, 'status': status if known else 'Unresolved',
             'source': actual.get('nba_source') if known else None,
             'pre_tip_status': _label(forecast.get('prelock_status')),
             'starter': _label(forecast.get('prelock_starter')),
             'role': _label(forecast.get('prelock_role')), 'support': _label(forecast.get('shadow_component_support')),
             'shadow_supported': conditional is not None, 'fd_errors': {}, 'minutes_errors': {},
             'component_errors': {}, 'component_rate_errors': {}, 'fd_rate_error': None,
             'play_brier': (probability - int(played))**2 if known and probability is not None else None}
        if played and all(value is not None for value in workload):
            p['minutes_errors'] = {k: v - minutes for k, v in zip(MINUTE_FIELDS, workload)}
        if played and conditional is not None:
            forecasts = [bounded(forecast[field], 0, 150) for field in FD_FIELDS[:-1]] + [conditional]
            if all(value is not None for value in forecasts):
                p['fd_errors'] = {k: v - points for k, v in zip(FD_FIELDS, forecasts)}
            p['component_errors'], p['component_rate_errors'] = _component_errors(
                components, actual, workload[-1], minutes)
            p['fd_rate_error'] = conditional / workload[-1] - points / minutes
        players.append(p)
    briers = [p['play_brier'] for p in players if p['play_brier'] is not None]
    versions = sorted(set(frozen.shadow_component_version.dropna()))
    return {'schema': SCHEMA, 'contest_id': receipt['contest_id'], 'slate_date': receipt['slate_date'],
            'policy_sha256': receipt['policy_sha256'], 'scenario': receipt['scenario'],
            'component_versions': versions, 'receipt_sha256': sha256(receipt_raw).hexdigest(),
            'coverage': {'pool': len(players), 'played': sum(p['status'] == 'Played' for p in players),
                         'dnp': sum(p['status'] == 'Did not play' for p in players),
                         'unresolved': sum(p['status'] == 'Unresolved' for p in players),
                         'shadow_supported': sum(p['shadow_supported'] for p in players),
                         'eligible': sum(p['eligible'] for p in players),
                         'selectable': sum(p['selectable'] for p in players)},
            'fd': {'all_played': _errors(players, 'fd_errors'),
                   'selectable_played': _errors([p for p in players if p['selectable']], 'fd_errors')},
            'minutes': _errors(players, 'minutes_errors'), 'components': _errors(players, 'component_errors'),
            'component_rates': _errors(players, 'component_rate_errors'),
            'fd_rate': _observation([p['fd_rate_error'] for p in players if p['fd_rate_error'] is not None]),
            'availability': {'n': len(briers), 'brier': mean(briers) if briers else None}, 'players': players}


def aggregate_component_grades(grades):
    """One receipt per date in each policy/scenario stream, with date-block intervals."""
    streams, seen = {}, set()
    for grade in grades:
        if grade.get('schema') != SCHEMA:
            raise ValueError('Wrong component grade schema')
        scope = (grade['policy_sha256'], grade['scenario'], tuple(grade['component_versions']))
        key = (scope, grade['slate_date'])
        if key in seen:
            raise ValueError('Choose one component capture per date and policy/scenario')
        seen.add(key)
        streams.setdefault(scope, []).append(grade)
    result = []
    for (policy, scenario, versions), group in streams.items():
        group.sort(key=lambda grade: grade['slate_date'])
        comparisons = {}
        for cohort in ('all_played', 'selectable_played'):
            support = [g['fd'][cohort] for g in group if g['fd'][cohort]]
            comparisons[cohort] = {'dates': len(support), 'players': sum(s[FD_FIELDS[0]]['n'] for s in support),
                'equal_date_mae': {k: mean(s[k]['mae'] for s in support) for k in FD_FIELDS} if support else {},
                'mae_delta_shadow_minus_baseline': {
                    baseline: _date_interval([s[FD_FIELDS[-1]]['mae'] - s[baseline]['mae'] for s in support])
                    for baseline in FD_FIELDS[:-1]}}
        result.append({'policy_sha256': policy, 'scenario': scenario, 'component_versions': list(versions),
                       'dates': [g['slate_date'] for g in group], 'comparison': comparisons})
    return result


def _date_interval(values):
    interval = None
    if len(values) > 1:
        draws = np.random.default_rng(137373).choice(values, (4000, len(values)), replace=True).mean(axis=1)
        interval = np.quantile(draws, [.025, .975]).tolist()
    return {'mean': mean(values) if values else None, 'date_block_interval95': interval}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    grade = commands.add_parser('grade', help='Score one saved component receipt against reviewed outcome CSV.')
    for name in ('receipt', 'contest', 'daily', 'actuals', 'output'):
        grade.add_argument('--' + name, type=Path, required=True)
    aggregate = commands.add_parser('aggregate', help='Compare independently graded dates on common support.')
    aggregate.add_argument('--grades', type=Path, nargs='+', required=True)
    aggregate.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.command == 'grade':
        actuals = pd.read_csv(BytesIO(args.actuals.read_bytes()), dtype={'fanduel_id': str})
        report = grade_component_shadow(args.receipt.read_bytes(), args.contest.read_bytes(),
                                        args.daily.read_bytes(), actuals)
    else:
        report = aggregate_component_grades([json.loads(path.read_bytes()) for path in args.grades])
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
