"""Historical NFL team matchup challenge. Not a live player projection."""
import argparse
import json
import math
import hashlib
from collections import defaultdict
from pathlib import Path
from statistics import mean

WEIGHTS = (0., .25, .5, .75, 1.)
METRICS = {'plays': ('plays', None), 'pass_plays': ('passPlays', None),
           'rush_plays': ('rushPlays', None),
           'pass_epa': ('passEpaSum', 'passEpaPlays'),
           'rush_epa': ('rushEpaSum', 'rushEpaPlays'),
           'success': ('successes', 'successPlays')}
COUNTS = ('plays','passPlays','rushPlays','epaPlays','passEpaPlays',
          'rushEpaPlays','successes','successPlays')
EPA = ('epaSum','passEpaSum','rushEpaSum')


def validate_inputs(rows):
    games = defaultdict(list)
    keys, weeks = set(), set()
    for raw in rows:
        r = dict(raw)
        year, week, gid = r['season'], r['week'], r['game_id']
        club, opponent = r['team'], r['opponent']
        if (type(year) is not int or year not in (2025, 2026)
                or type(week) is not int or not 1 <= week <= (18 if year == 2025 else 11)
                or not isinstance(club, str) or not isinstance(opponent, str)
                or not club or not opponent or club == opponent
                or gid not in (f'{year}_{week:02d}_{club}_{opponent}',
                               f'{year}_{week:02d}_{opponent}_{club}')
                or (gid, club) in keys or (year, week, club) in weeks):
            raise ValueError('Invalid or duplicate team-game identity')
        keys.add((gid, club))
        weeks.add((year, week, club))
        if any(type(r[k]) is not int or not 0 <= r[k] <= 200 for k in COUNTS):
            raise ValueError('Invalid workload count')
        if (r['plays'] != r['passPlays'] + r['rushPlays']
                or not 0 < r['passEpaPlays'] <= r['passPlays']
                or not 0 < r['rushEpaPlays'] <= r['rushPlays']
                or r['epaPlays'] != r['passEpaPlays'] + r['rushEpaPlays']
                or not 0 < r['successPlays'] <= r['plays']
                or r['successes'] > r['successPlays']
                or any(type(r[k]) not in (int,float) or not math.isfinite(r[k]) for k in EPA)):
            raise ValueError('Invalid component totals or denominators')
        games[gid].append(r)
    for pair in games.values():
        if len(pair) != 2 or pair[0]['team'] != pair[1]['opponent'] or pair[1]['team'] != pair[0]['opponent']:
            raise ValueError('Both opposing team records are required')
    return [r for gid in sorted(games) for r in sorted(games[gid], key=lambda r:r['team'])]


def forecasts(rows):
    rows = validate_inputs(rows)
    history = defaultdict(list)
    lookup = {(r['game_id'],r['team']):r for r in rows}
    for r in rows:
        history[r['season'],r['team']].append(r)
    for group in history.values():
        group.sort(key=lambda r:r['week'])
    detail = []
    for r in rows:
        def prior(team):
            return [p for p in history[r['season'],team] if p['week'] < r['week']][-4:]
        own, opp = prior(r['team']), prior(r['opponent'])
        if len(own)!=4 or len(opp)!=4:
            continue
        # Opponent defensive history is the offense of its four earlier opponents.
        defense = [lookup[p['game_id'],p['opponent']] for p in opp]
        for metric,(numerator,denominator) in METRICS.items():
            def value(group):
                if denominator:
                    return sum(p[numerator] for p in group)/sum(p[denominator] for p in group)
                return mean(p[numerator] for p in group)
            detail.append(dict(season=r['season'],week=r['week'],game_id=r['game_id'],
                               team=r['team'],metric=metric,actual=value([r]),
                               baseline=value(own),opponent=value(defense),
                               offense_history_games=[p['game_id'] for p in own],
                               defense_history_games=[p['game_id'] for p in defense]))
    return detail


def mae(rows, weight):
    return mean(abs(r['actual']-((1-weight)*r['baseline']+weight*r['opponent'])) for r in rows)


def summarize(rows, weight):
    if not rows:
        return None
    return dict(n=len(rows), games=len({r['game_id'] for r in rows}),
                baseline=mae(rows,0), fitted=mae(rows,weight), opponent_only=mae(rows,1))


def review_matchup_transfer(rows):
    detail = forecasts(rows)
    summary = {}
    for metric in METRICS:
        train = [r for r in detail if r['metric']==metric and r['season']==2025]
        test = [r for r in detail if r['metric']==metric and r['season']==2026]
        if len(train)<20 or len(test)<10:
            raise ValueError('Insufficient training or evaluation support')
        losses = [mae(train,w) for w in WEIGHTS]
        weight = next(w for w,loss in zip(WEIGHTS,losses) if loss<=min(losses)+1e-12)
        summary[metric] = dict(weight=weight, train_n=len(train), train_mae=losses,
                               evaluation=summarize(test,weight),
                               complete_weeks_1_to_10=summarize([r for r in test if r['week']<=10],weight),
                               weeks={str(w):summarize([r for r in test if r['week']==w],weight)
                                      for w in sorted({r['week'] for r in test})})
    return dict(research_only=True, summary=summary, forecasts=detail,
                warning='Retrospective matched team games, not current player forecasts. '
                'Earlier publication chronology and complete history coverage require independent verification. '
                'No scoring promotion.')


def review_archive(path):
    raw = path.read_bytes()
    if len(raw)>2_000_000:
        raise ValueError('Research packet exceeds size limit')
    packet = json.loads(raw)
    result = review_matchup_transfer(packet['inputs'])
    return dict(result,input_sha256=hashlib.sha256(raw).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input_json',type=Path)
    print(json.dumps(review_archive(parser.parse_args().input_json),indent=2,allow_nan=False))
