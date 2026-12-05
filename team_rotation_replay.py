"""Historical shadow forecasts with a team budget and an explicit residual."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from math import isfinite, sqrt
from pathlib import Path
from statistics import mean

import pandas as pd

from nfl_joint_workload_efficiency import FIELDS, LIMIT, fit_volume, load, make_pairs, volume
from slate_import import player_key, team_code

RECENCY = (0., .25, .5, .75, 1.)


def workload_forecast(history, budget, recent_weight, *, out=(), reserve=0.):
    """Mix four-game and last-two shares. Unassigned and OUT shares stay residual.

    Each history entry pairs recognized player counts with a complete team
    denominator. A missing identity has no named allocation in that game.
    The residual is part of the budget and is never an individual forecast.
    """
    if len(history) != 4 or not 0 <= recent_weight <= 1 or not 0 <= reserve <= budget < float("inf"):
        raise ValueError('Four earlier team games and valid budget and weight required')
    weights = [(1 - recent_weight) / 4 + (recent_weight / 2 if i >= 2 else 0) for i in range(4)]
    forecasts = defaultdict(float)
    blocked = set(out)
    for (named, total), weight in zip(history, weights):
        if (not isfinite(total) or total <= 0 or
                any(not isfinite(n) or n < 0 for n in named.values()) or sum(named.values()) > total + 1e-8):
            raise ValueError('Invalid counts or team denominator')
        for player, count in named.items():
            forecasts[player] += 0. if player in blocked else (budget - reserve) * weight * count / total
    residual = budget - sum(forecasts.values())
    return dict(forecasts), max(0., residual)


def _nba_teams(records):
    teams = defaultdict(dict)
    invalid = set()
    for row in records:
        key = row['game_date'][:10], row['team'], row['game']
        pid, minutes = row['nba_id'], row['minutes']
        if pid in teams[key] or not isfinite(minutes) or not 0 < minutes <= 48:
            invalid.add(key)
        teams[key][pid] = minutes
    days = Counter((day, team) for day, team, _ in teams)
    return [(day, team, values if key not in invalid and days[day, team] == 1
             and abs(sum(values.values()) - 240) <= .1 else None)
            for key, values in sorted(teams.items()) for day, team, _ in [key]]


def _score(rows, policy, actual='actual'):
    if not rows:
        return {'n': 0}
    errors = [r[policy] - r[actual] for r in rows]
    return {'n': len(rows), 'mae': mean(map(abs, errors)),
            'rmse': sqrt(mean(e * e for e in errors)), 'bias': mean(errors)}


def nba_replay(records, train_before):
    histories = defaultdict(list)
    rows, residuals, excluded = [], [], Counter()
    for day, team, target in _nba_teams(records):
        before = histories[team][-4:]
        histories[team].append((day, target))
        if target is None:
            excluded['overtime_or_incomplete_team_box'] += 1
            continue
        if len(before) < 4 or any(values is None or date >= day for date, values in before):
            excluded['short_or_incomplete_history'] += 1
            continue
        source = [(values, sum(values.values())) for _, values in before]
        forecasts = {w: workload_forecast(source, 240., w)[0] for w in RECENCY}
        named = set(forecasts[0])
        residuals.append({'date': day, 'team': team, 'actual': sum(v for p, v in target.items() if p not in named)})
        _, latest = before[-1]
        for pid in sorted(named):
            rows.append({'date': day, 'team': team, 'actual': target.get(pid, 0.),
                         'last_game': latest.get(pid, 0.), 'recent': pid in latest,
                         **{w: forecasts[w][pid] for w in RECENCY}})
    train = [r for r in rows if r['date'] < train_before]
    test = [r for r in rows if r['date'] >= train_before]
    if not train or not test:
        raise ValueError('Training and holdout with team history required')
    weight = min(RECENCY, key=lambda w: _score(train, w)['mae'])
    held_teams = [r for r in residuals if r['date'] >= train_before]
    # Freeze the observed non-window rotation minutes on earlier teams.
    reserve = mean(r['actual'] for r in residuals if r['date'] < train_before)
    for row in test:
        row['selected_with_reserve'] = row[weight] * (240 - reserve) / 240
    for row in held_teams:
        row['no_reserve'] = 0.
        row['training_reserve'] = reserve
    return {
        'train_n': len(train), 'weight': weight, 'train_before': train_before,
        'test_team_games': len(held_teams), 'test_dates': len({r['date'] for r in held_teams}),
        'frozen_other_minutes': reserve,
        'other_minutes': {method: _score(held_teams, method) for method in ('no_reserve', 'training_reserve')},
        'test_previously_unseen_player_minutes': sum(r['actual'] for r in held_teams),
        'test_unseen_minutes_per_team': mean(r['actual'] for r in held_teams),
        'overall': {str(k): _score(test, k) for k in (*RECENCY, 'last_game', 'selected_with_reserve')},
        'last_game_absent': {str(k): _score([r for r in test if not r['recent']], k) for k in (*RECENCY, 'last_game', 'selected_with_reserve')},
        'by_date': {day: {'four_game': _score(group, 0.), 'selected': _score(group, weight)}
                    for day in sorted({r['date'] for r in test}) for group in [[r for r in test if r['date'] == day]]},
        'excluded_team_games': dict(excluded),
    }


def nba_contest_replay(records, contest, *, day, weight, reserve):
    """Compare the frozen historical forecast on the archived reviewed pool."""
    history = defaultdict(list)
    identities = defaultdict(set)
    for date, team, minutes in _nba_teams(records):
        if date < day:
            history[team_code(team)].append(minutes)
    for row in records:
        if row['game_date'][:10] < day:
            identities[team_code(row['team']), player_key(row['player'])].add(row['nba_id'])
    budgets = {}
    for club, games in history.items():
        previous = games[-4:]
        if len(previous) == 4 and all(minutes is not None for minutes in previous):
            budgets[club] = workload_forecast(
                [(minutes, sum(minutes.values())) for minutes in previous], 240., weight, reserve=reserve,
            )[0]
    if contest.id.isna().any() or not contest.id.is_unique:
        raise ValueError('Archived contest IDs must be unique')
    accepted, excluded = [], Counter()
    for row in contest.itertuples():
        club = team_code(row.team)
        ids = identities[club, player_key(row.name)]
        if len(ids) != 1:
            excluded['unresolved_history_identity'] += 1
            continue
        pid = next(iter(ids))
        if pid not in budgets.get(club, {}):
            excluded['insufficient_complete_team_history'] += 1
            continue
        if not all(isfinite(x) for x in (row.minutes, row.review_minutes, row.actual_minutes)):
            excluded['unavailable_minutes'] += 1
            continue
        accepted.append({'actual': row.actual_minutes, 'daily': row.minutes,
                         'reviewed': row.review_minutes, 'rotation': budgets[club][pid],
                         'injury': row.in_game_injury})
    return {'all': {k: _score(accepted, k) for k in ('daily', 'reviewed', 'rotation')},
            'injury_excluded': {k: _score([r for r in accepted if not r['injury']], k)
                                for k in ('daily', 'reviewed', 'rotation')},
            'excluded': dict(excluded)}



def nfl_replay(root, train_year, test_year):
    limits = {year: LIMIT.get(year, 18) for year in (train_year, test_year)}
    manifest, teams, totals, records, coverage = load(root, limits=limits)
    pairs, _ = make_pairs(teams, totals, records, 0)
    observations = defaultdict(dict)
    schedules = defaultdict(dict)
    for (game, club, pid), row in records.items():
        if row.offense_snaps > 0:
            observations[game, club][pid] = row
    for (year, team, week), match in teams.items():
        schedules[year, team][week] = match
    results = {}
    for field in FIELDS:
        incumbent = pairs[(pairs.season == train_year) & (pairs.metric == field)]
        regulars = pairs[(pairs.season == test_year) & (pairs.metric == field)]
        recency, opponent_weight = fit_volume(incumbent)
        regular_forecasts = dict(zip(zip(regulars.game, regulars.team, regulars.id),
                                     volume(regulars, recency, opponent_weight)))
        rows, other = [], []
        for (year, team, week), (game, opponent) in sorted(teams.items()):
            home = schedules[year, team]
            away = schedules[year, opponent]
            own = [home[w][0] for w in sorted(w for w in home if w < week)[-4:]]
            opp = [away[w] for w in sorted(w for w in away if w < week)[-4:]]
            if len(own) != 4 or len(opp) != 4:
                continue
            if not all((g, team) in totals for g in own) or not all(k in totals for k in opp):
                continue
            source = [({pid: getattr(r, field) for pid, r in observations[g, team].items()}, totals[g, team][field])
                      for g in own]
            if any(total <= 0 for _, total in source):
                continue
            budget = (1 - opponent_weight) * mean(total for _, total in source) + opponent_weight * mean(totals[k][field] for k in opp)
            variants = {w: workload_forecast(source, budget, w) for w in RECENCY}
            named = variants[0][0]
            if year == test_year:
                actual_named = sum(getattr(r, field) for pid, r in observations[game, team].items() if pid in named)
                if (game, team) in totals:
                    other.append({'actual': totals[game, team][field] - actual_named,
                                  **{w: variants[w][1] for w in RECENCY}})
            for pid, actual in observations[game, team].items():
                if pid in named:
                    rows.append({'year': year, 'week': week, 'game': game, 'team': team,
                                 'incumbent': regular_forecasts.get((game, team, pid)), 'actual': getattr(actual, field),
                                 **{w: variants[w][0][pid] for w in RECENCY}})
        train = [r for r in rows if r['year'] == train_year]
        test = [r for r in rows if r['year'] == test_year]
        chosen = min(RECENCY, key=lambda w: _score(train, w)['mae'])
        results[field] = {
            'train_n': len(train), 'incumbent_recency': recency, 'opponent_weight': opponent_weight,
            'chosen_recency': chosen, 'test_games': len({r['game'] for r in test}),
            'overall': {'incumbent_share_weight': _score(test, recency), 'selected': _score(test, chosen)},
            'regulars': {str(w): _score([r for r in test if r['incumbent'] is not None], w)
                         for w in ('incumbent', *sorted({recency, chosen}))},
            'intermittent': {str(w): _score([r for r in test if r['incumbent'] is None], w)
                             for w in sorted({recency, chosen})},
            'other_opportunities': {'incumbent_share_weight': _score(other, recency), 'selected': _score(other, chosen)},
            'by_week': {str(w): {'incumbent_share_weight': _score(g, recency), 'selected': _score(g, chosen)}
                        for w in sorted({r['week'] for r in test}) for g in [[r for r in test if r['week'] == w]]},
        }
    return {'seasons': [train_year, test_year], 'input_hashes': {k: m['sha256'] for k, m in manifest.items()},
            'source_coverage': coverage, 'channels': results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--nba', type=Path, required=True)
    parser.add_argument('--nba-contest', type=Path)
    parser.add_argument('--nba-contest-day')
    parser.add_argument('--nfl-old', type=Path, required=True)
    parser.add_argument('--nfl-recent', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if bool(args.nba_contest) != bool(args.nba_contest_day):
        parser.error('The archived NBA contest requires its date')
    source = args.nba.read_bytes()
    records = json.loads(source)
    nba = nba_replay(records, '2026-11-18')
    if args.nba_contest:
        if args.nba_contest_day <= max(row['game_date'][:10] for row in records):
            parser.error('The NBA contest must follow the entire roster training and replay archive')
        nba['contest'] = nba_contest_replay(records, pd.read_csv(args.nba_contest), day=args.nba_contest_day,
                                             weight=nba['weight'], reserve=nba['frozen_other_minutes'])
        nba['contest_input_sha256'] = hashlib.sha256(args.nba_contest.read_bytes()).hexdigest()
    report = {'nba_source_sha256': hashlib.sha256(source).hexdigest(),
              'nba': nba,
              'nfl': [nfl_replay(args.nfl_old, 2023, 2024), nfl_replay(args.nfl_recent, 2025, 2026)]}
    args.output.write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
