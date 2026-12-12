"""Research-only Thanksgiving paired forecast and game-sensitivity audit."""
import argparse
import ast
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from nfl_sunday_transfer_review import game_week

GAMES = ('CHI@DET', 'PHI@DAL', 'KC@BUF')
TEAMS = {team: game for game in GAMES for team in game.split('@')}
POSITIONS = ('QB', 'RB', 'WR', 'TE')


def finite(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError('Nonfinite forecast or outcome')
    return value


def validated(rows, component=False):
    accepted = []
    seen = set()
    for raw in rows:
        row = dict(raw)
        team, pid, position = row['team'], row['player_id'], row['position']
        channel = row['channel'] if component else None
        key = (pid, channel)
        if (not pid.startswith('137123-') or not pid[7:].isdigit()
                or team not in TEAMS or position not in POSITIONS or key in seen
                or (component and channel not in ('receiving', 'rushing'))):
            raise ValueError('Invalid or duplicate paired identity')
        seen.add(key)
        prior = ast.literal_eval(row['prior_games'])
        if not isinstance(prior, list) or len(prior) != 4 or len(set(prior)) != 4:
            raise ValueError('Expected four distinct earlier games')
        weeks = [game_week(game, 2026) for game in prior]
        if (weeks != sorted(weeks) or len(set(weeks)) != 4 or max(weeks) >= 12
                or any(team not in game.split('_')[2:] for game in prior)):
            raise ValueError('Invalid historical window')
        row['matchup'] = TEAMS[team]
        fields = ['actual', 'daily']
        fields += ['actual_history', 'expected_history', 'observed_volume',
                   'daily_volume', 'prior_volume'] if component else ['history']
        for field in fields:
            row[field] = finite(row[field])
        if component:
            weight = .75 if channel == 'receiving' else 1.
            row['fixed_expected'] = (1-weight)*row['actual_history'] + weight*row['expected_history']
            for field in ('route_volume', 'route_expected', 'blend_route_expected'):
                row[field] = finite(row[field]) if row[field] not in ('', None) else None
            if min(row[k] for k in ('observed_volume', 'daily_volume', 'prior_volume')) < 0:
                raise ValueError('Negative opportunity count')
        else:
            row['half_blend'] = (row['daily'] + row['history'])/2
            row['reference_4for4'] = (finite(row['reference_4for4'])
                                      if row['reference_4for4'] not in ('', None) else None)
        accepted.append(row)
    if not accepted:
        raise ValueError('Empty paired forecast cohort')
    return accepted


def metrics(rows, fields, actual='actual'):
    if not rows:
        return None
    return {'n': len(rows), 'mae': {k: mean(abs(r[k]-r[actual]) for r in rows) for k in fields},
            'bias': {k: mean(r[k]-r[actual] for r in rows) for k in fields}}


def game_sensitivity(rows, fields):
    return {game: {'included_game': metrics([r for r in rows if r['matchup'] == game], fields),
                   'excluded_game': metrics([r for r in rows if r['matchup'] != game], fields)}
            for game in GAMES}


def review(total_rows, component_rows):
    total = validated(total_rows)
    components = validated(component_rows, component=True)
    keys = ('daily', 'history', 'half_blend')
    refs = [r for r in total if r['reference_4for4'] is not None]
    ref_keys = (*keys, 'reference_4for4')
    # Match all component identities back to the exact paired total cohort.
    ids = {r['player_id']: r for r in total}
    for row in components:
        other = ids.get(row['player_id'])
        if other is None or any(row[k] != other[k] for k in ('team', 'position', 'prior_games')):
            raise ValueError('Component and total identity/window mismatch')
    out = {'research_only': True, 'total': metrics(total, keys),
           'by_position': {p: metrics([r for r in total if r['position'] == p], keys)
                           for p in POSITIONS},
           'game_sensitivity': game_sensitivity(total, keys),
           'reference': metrics(refs, ref_keys), 'components': {}}
    # Fixed reference influence check: remove largest absolute daily/history disagreement.
    if len(refs) > 1:
        influential = min(refs, key=lambda r: (-abs(r['daily']-r['history']), r['player_id']))
        out['reference_without_largest_disagreement'] = metrics(
            [r for r in refs if r['player_id'] != influential['player_id']], ref_keys)
        out['removed_reference_id'] = influential['player_id']
    ck = ('daily', 'actual_history', 'expected_history', 'fixed_expected')
    for channel in ('receiving', 'rushing'):
        rows = [r for r in components if r['channel'] == channel]
        out['components'][channel] = {'overall': metrics(rows, ck),
                                      'game_sensitivity': game_sensitivity(rows, ck)}
        if channel == 'receiving':
            route_fields = ('route_volume', 'route_expected', 'blend_route_expected')
            routes = [r for r in rows if all(r[k] is not None for k in route_fields)]
            out['components'][channel]['paired_routes'] = metrics(
                routes, (*ck, 'route_expected', 'blend_route_expected'))
            out['components'][channel]['paired_targets'] = metrics(
                routes, ('daily_volume', 'prior_volume', 'route_volume'), 'observed_volume')
    return out


def review_archive(path):
    raw = path.read_bytes()
    with ZipFile(io.BytesIO(raw)) as z:
        def read(name):
            if z.namelist().count(name) != 1 or z.getinfo(name).file_size > 2_000_000:
                raise ValueError('Missing, duplicate or oversized evidence member')
            return list(csv.DictReader(io.StringIO(z.read(name).decode('utf-8-sig'))))
        result = review(read('thanksgiving-total-paired.csv'), read('thanksgiving-components-paired.csv'))
    return {**result, 'archive_sha256': hashlib.sha256(raw).hexdigest()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    print(json.dumps(review_archive(parser.parse_args().archive), indent=2, allow_nan=False))
