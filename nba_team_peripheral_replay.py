"""NBA historical team-volume challenger for rebounds and assists, at common minutes."""
import argparse
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from statistics import mean

COMPONENTS = {'reboundsTotal': 1.2, 'assists': 1.5}
WEIGHTS = (0., .25, .5, .75, 1.)
SPLIT = '2026-11-15'


def _verified_games(records):
    boxes = defaultdict(lambda: defaultdict(dict))
    dates = {}
    for row in records:
        day = row['game_date']
        date.fromisoformat(day)
        match = re.search(r'-([0-9]{10})/box-score$', row['source'])
        if not match:
            raise ValueError('Missing exact official game identity')
        game = match[1]
        teams = tuple(sorted(row['game'].split('@')))
        if len(teams) != 2 or teams[0] == teams[1] or row['team'] not in teams:
            raise ValueError('Invalid team scope')
        if dates.setdefault(game, (day, teams)) != (day, teams):
            raise ValueError('Conflicting official game scope')
        players = boxes[game][row['team']]
        if row['nba_id'] in players:
            raise ValueError('Duplicate official player box')
        players[row['nba_id']] = row
    games_by_team = defaultdict(list)
    accepted = {}
    for game, (day, clubs) in dates.items():
        for club in clubs:
            games_by_team[club].append((day, game))
        grouped = boxes[game]
        if (set(grouped[clubs[0]]) & set(grouped[clubs[1]]) or
                any(not isfinite(r['minutes']) or not 0 < r['minutes'] <= 68
                    or any(type(r[k]) is not int or r[k] < 0 for k in COMPONENTS)
                    for club in clubs for r in grouped[club].values())):
            continue
        minutes = [sum(r['minutes'] for r in grouped[club].values()) for club in clubs]
        # Both teams need complete regulation or overtime player minutes and
        # basic peripheral counts. Use per-48 totals to normalize overtime.
        if any(len(grouped[club]) < 5 or abs(m - (240 + 25*round((m-240)/25))) > .25
               or not 239.75 <= m <= 340.25 for club, m in zip(clubs, minutes)):
            continue
        if abs(minutes[0] - minutes[1]) > .25:
            continue
        accepted[game] = {club:{'players':grouped[club], 'other':other,
                                'total':{k:240 * sum(r[k] for r in grouped[club].values()) / m
                                         for k in COMPONENTS}}
                          for (club, other), m in zip((clubs, clubs[::-1]), minutes)}
    return games_by_team, accepted


def forecasts(records):
    calendars, boxes = _verified_games(records)
    history = {}
    for club, calendar in calendars.items():
        ordered = sorted(calendar)
        for index, (day, game) in enumerate(ordered):
            prior = ordered[max(0, index-6):index]
            if (len(prior) == 6 and len({d for d,_ in prior}) == 6 and prior[-1][0] < day and
                    all(g in boxes for _,g in prior)):
                history[game,club] = [g for _,g in prior]

    rows, missing = [], Counter()
    for game, clubs in boxes.items():
        for club, target in clubs.items():
            opponent = target['other']
            own_games, rival_games = history.get((game, club)), history.get((game, opponent))
            if own_games is None or rival_games is None:
                missing['incomplete_prior_game_window'] += len(target['players'])
                continue
            own = [boxes[g][club] for g in own_games]
            allowed = [boxes[g][boxes[g][opponent]['other']]['total'] for g in rival_games]
            own_totals = {k:mean(team['total'][k] for team in own) for k in COMPONENTS}
            opponent_totals = {k:mean(team[k] for team in allowed) for k in COMPONENTS}
            for pid, actual in target['players'].items():
                prior = [box['players'].get(pid) for box in own]
                if any(p is None or p['minutes'] < 5 for p in prior) or actual['minutes'] < 5:
                    missing['unsupported_played_window'] += 1
                    continue
                minutes = [p['minutes'] for p in prior]
                estimate = min(48., .75*mean(minutes) + .25*mean(minutes[-2:]))
                personal, team_based = {}, {}
                for key in COMPONENTS:
                    count = sum(p[key] for p in prior)
                    exposure = sum(m * team['total'][key] for m, team in zip(minutes, own))
                    if exposure <= 0:
                        raise ValueError('Missing observed team opportunity volume')
                    personal[key] = estimate * count / sum(minutes)
                    team_based[key] = estimate * count / exposure * (.75*own_totals[key] + .25*opponent_totals[key])
                rows.append(dict(day=actual['game_date'], game=game, team=club, nba_id=pid, projected_minutes=estimate,
                                 actual={k:actual[k] for k in COMPONENTS}, personal=personal, team_volume=team_based))
    return rows, dict(verified_games=len(boxes), matched_rows=len(rows), exclusions=dict(missing))


def grade(rows, weights):
    dated = defaultdict(list)
    for row in rows:
        predicted = {k:row['personal'][k] + weights[k]*(row['team_volume'][k]-row['personal'][k]) for k in COMPONENTS}
        residuals = {k:predicted[k]-row['actual'][k] for k in COMPONENTS}
        dated[row['day']].append(dict({k:abs(v) for k,v in residuals.items()},
                                     peripheral_fd=abs(sum(residuals[k]*w for k,w in COMPONENTS.items()))))
    return dict(rows=len(rows), games=len({r['game'] for r in rows}), dates=len(dated),
                equal_date_mae={k:mean(mean(row[k] for row in date_rows) for date_rows in dated.values())
                                for k in (*COMPONENTS, 'peripheral_fd')})


def replay(rows, split=SPLIT):
    earlier = [r for r in rows if r['day'] < split]
    later = [r for r in rows if r['day'] >= split]
    if min(len(earlier),len(later)) < 100:
        raise ValueError('Insufficient chronological common support')
    baseline = dict.fromkeys(COMPONENTS, 0.)
    fitted = {k:min(WEIGHTS, key=lambda w:(grade(earlier, {**baseline,k:w})['equal_date_mae'][k],w))
              for k in COMPONENTS}
    return dict(split=split, fitted_weights=fitted, training=grade(earlier,fitted),
                evaluation={label:grade(later, weights) for label,weights in (
                    ('personal_minutes_rate',baseline),('earlier_fit',fitted),
                    ('full_team_volume_sensitivity',dict.fromkeys(COMPONENTS,1.)))})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raw = args.archive.read_bytes()
    rows, coverage = forecasts(json.loads(raw))
    result = dict(research_only=True, input_sha256=sha256(raw).hexdigest(), coverage=coverage, **replay(rows))
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
