"""Freeze NFL receiving research forecasts before kickoff using original slate exports."""

import argparse
from collections import Counter
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from math import expm1, isfinite
from pathlib import Path
import re
from zoneinfo import ZoneInfo

import pandas as pd

from nfl_coherent_receiving import RECEIVING, _contest_history, _receiving_inputs, _score_forecasts
from nfl_daily_audit import audit_nfl_daily, game, raw_bytes, team
from nfl_joint_workload_efficiency import POS, WEIGHTS, load

ET = ZoneInfo('America/New_York')
LABEL = 'contest_roster_exact'
METHOD_PREFIXES = {'history_direct': 'incumbent', 'td_calibrated': 'td_calibrated', 'coherent': 'coherent'}


def _stamp(value):
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise ValueError('An ISO timestamp with a timezone is required') from exc
    if parsed.utcoffset() is None:
        raise ValueError('An ISO timestamp with a timezone is required')
    return parsed.astimezone(timezone.utc)


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _crosswalk(raw, ids, capture):
    reader = csv.DictReader(io.StringIO(raw_bytes(raw).decode('utf-8-sig')))
    fields = {'id', 'gsis_id', 'team', 'observed_at', 'source'}
    if reader.fieldnames is None or len(reader.fieldnames) != len(fields) or set(reader.fieldnames) != fields:
        raise ValueError('Expected identity CSV with id, gsis_id, team, observed_at, source')
    result = {}
    seen = set()
    for row in reader:
        pid, gid = row['id'], row['gsis_id']
        club = team(row['team'])
        if (pid in result or pid not in ids or club != ids[pid] or not re.fullmatch(r'00-\d{7}', gid or '')
                or (club, gid) in seen or not (row['source'] or '').strip()):
            raise ValueError('Ambiguous or mismatched contest identity')
        observed = _stamp(row['observed_at'])
        if observed > capture:
            raise ValueError('Identity evidence observed after capture')
        seen.add((club, gid))
        result[pid] = {'gsis_id': gid, 'source': row['source'], 'observed_at': observed.isoformat()}
    return result


def _kickoffs(schedule, season, week, matchups, captured):
    regular = schedule[(schedule.season == season) & (schedule.week == week) & (schedule.game_type == 'REG')]
    times = {}
    for row in regular.itertuples():
        matchup = game(f'{row.away_team}@{row.home_team}')
        if matchup not in matchups:
            continue
        if matchup in times:
            raise ValueError('Duplicate official matchup')
        try:
            times[matchup] = datetime.fromisoformat(f'{row.gameday}T{row.gametime}').replace(tzinfo=ET)
        except ValueError as exc:
            raise ValueError('Missing or invalid scheduled kickoff') from exc
    if set(times) != matchups or any(captured >= tip for tip in times.values()):
        raise ValueError('Capture requires a complete schedule and precedes every contest kickoff')
    return {name: tip.astimezone(timezone.utc).isoformat() for name, tip in sorted(times.items())}


def _check_policy(policy, season):
    train, test = policy.get('train_year'), policy.get('test_year')
    if not isinstance(train, int) or not isinstance(test, int) or not train < test <= season:
        raise ValueError('A prior-season-trained receiving policy is required')
    for key in ('incumbent_strengths', 'coherent_strengths'):
        weights = policy.get(key)
        if (not isinstance(weights, dict) or set(weights) != set(RECEIVING)
                or not all(type(k) in (int, float) and isfinite(k) and k >= 0 for k in weights.values())):
            raise ValueError('Invalid receiving component strengths')
    td = policy.get('direct_td_brier_strength')
    if type(td) not in (int, float) or not isfinite(td) or td < 0:
        raise ValueError('Invalid direct touchdown strength')


def build_receiving_shadow(archive, contest_raw, daily_raw, identity_raw, policy_raw, *,
                           contest_id, season, week, captured_at, single_game=False):
    """Create a full-pool capture receipt with covered shadow rows and coverage gaps."""
    if type(week) is not int or not 5 <= week <= 18:
        raise ValueError('Receiving shadow requires regular-season week 5–18')
    captured = _stamp(captured_at)
    policy = json.loads(policy_raw)
    _check_policy(policy, season)
    audit = audit_nfl_daily(contest_raw, daily_raw, contest_id=contest_id, single_game=single_game)
    identities = _crosswalk(identity_raw, {p['player_id']: team(p['team']) for p in audit['players']}, captured)
    manifest = json.loads((archive / 'summary.json').read_bytes())['provenance']
    years = {int(key.split('_')[1]) for key in manifest if re.fullmatch(r'player_\d{4}', key)}
    if season not in years or any(year > season for year in years):
        raise ValueError('Historical archive must include the current season and no later seasons')
    limits = {year: 18 if year < season else week - 1 for year in sorted(years)}
    source, teams, _, history, _ = load(archive, limits=limits)
    scheduled = pd.read_csv(archive / 'schedule.csv')
    dates = _kickoffs(scheduled, season, week, {game(p['game']) for p in audit['players']}, captured)
    pregame_pool, status, excluded = [], {}, Counter()
    for p in audit['players']:
        pid, position, target = p['player_id'], p['positions'][0], p['targets']
        reason = None
        if p['status'] == 'out':
            reason = 'contest_out'
        elif position not in POS:
            reason = 'unsupported_position'
        elif pid not in identities:
            reason = 'unverified_identity'
        elif p['issues'] or target is None or target < 0:
            reason = 'unverified_daily_targets'
        if reason:
            status[pid] = reason
            excluded[reason] += 1
            continue
        pregame_pool.append({
            'id': pid, 'pos': position, 'team': team(p['team']), 'game': game(p['game']),
            'identity_match': LABEL, 'daily_exact_total_match': True, 'gsis_id': identities[pid]['gsis_id'],
            'daily_targets': target, 'daily_fd': p['projection_fd'], 'daily_row': p['daily_row'],
        })
        status[pid] = 'insufficient_or_inconsistent_history'
    projections = []
    if pregame_pool:
        matched, prior_exclusions = _contest_history(
            pd.DataFrame(pregame_pool), teams, history, season=season, week=week, identity_label=LABEL,
        )
        excluded.update(prior_exclusions)
        if not matched.empty:
            eligible = _receiving_inputs(matched)
            excluded['incoherent_rates'] += len(matched) - len(eligible)
            _score_forecasts(eligible, eligible.daily_targets, policy['incumbent_strengths'],
                             policy['direct_td_brier_strength'], policy['coherent_strengths'])
            for row in eligible.to_dict('records'):
                variants = {}
                for label, prefix in METHOD_PREFIXES.items():
                    counts = {key: row[prefix + '_' + key] for key in RECEIVING}
                    variants[label] = {
                        **counts, 'receiving_fd': sum(WEIGHTS[key] * value for key, value in counts.items()),
                        'any_receiving_td_probability': -expm1(-counts['receiving_tds']),
                    }
                pid = row['id']
                status[pid] = 'forecast'
                projections.append({
                    'id': pid, 'game': row['game'], 'team': row['team'], 'position': row['pos'],
                    'identity': identities[pid], 'prior_targets': row['prior_n'],
                    'daily_targets': row['daily_targets'], 'daily_fd': row['daily_fd'], 'daily_row': row['daily_row'],
                    'forecasts': variants,
                })
    return {
        'schema': 'nfl-receiving-shadow-v1', 'status': 'shadow', 'contest_id': str(contest_id),
        'season': season, 'week': week, 'single_game': single_game, 'captured_at': captured.isoformat(),
        'scheduled_kickoffs': dates, 'historical_cutoff_week': week - 1,
        'hashes': {
            'contest': audit['contest_sha256'], 'daily': audit['daily_sha256'],
            'identities': _hash(raw_bytes(identity_raw)), 'policy': _hash(policy_raw),
            'history': {key: meta['sha256'] for key, meta in source.items()},
        },
        'coverage': {'contest_players': audit['contest_players'], 'predicted': len(projections),
                     'excluded': {key: count for key, count in excluded.items() if count}},
        'player_status': status, 'projections': projections,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('archive', 'contest', 'daily', 'identities', 'policy', 'output'):
        parser.add_argument('--' + field, type=Path, required=True)
    parser.add_argument('--contest-id', required=True)
    parser.add_argument('--season', type=int, required=True)
    parser.add_argument('--week', type=int, required=True)
    parser.add_argument('--captured-at', required=True)
    parser.add_argument('--single-game', action='store_true')
    args = parser.parse_args()
    result = build_receiving_shadow(
        args.archive, args.contest.read_bytes(), args.daily.read_bytes(),
        args.identities.read_bytes(), args.policy.read_bytes(), contest_id=args.contest_id,
        season=args.season, week=args.week, captured_at=args.captured_at, single_game=args.single_game,
    )
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
