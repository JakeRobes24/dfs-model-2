"""Withhold DAILY from verified historical NBA inputs and grade the production scorer.

Run with PYTHONPATH=. and either --frozen-checkpoint or --nov29-archive, plus
--final-boxes containing the JSON returned by slate_results.collect_final_boxes.
The CLI emits aggregate diagnostics and artifact hashes. Keep source files private.
"""
from argparse import ArgumentParser
from datetime import date
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pandas as pd

from model import optimizer_pool_report
from nba_frozen_research import mark_conditional_pool, restore_research
from slate_execution import unpack
from slate_import import field, game_code, matchup_key, read_export, reconcile_exports, team_code
from slate_research import DFF, ET, PROPSIMS, match_public, score_slate
from slate_results import compare_results, game_matchup


def unique_index(rows, column, *, drop=True):
    if not rows[column].is_unique:
        raise ValueError(f'Archived {column} must be unique')
    return rows.set_index(column, drop=drop)


def frozen_inputs(raw):
    manifest, files = unpack(raw)
    contest, daily = files['contest.csv'], files['daily.csv']
    pool, contest_id, _ = reconcile_exports(contest, daily)
    if contest_id != manifest['contest_id']:
        raise ValueError('Checkpoint contest does not match the original export')
    slate = date.fromisoformat(manifest['slate_date'])
    recorded = json.loads(files.get('receipt.json', b'{}')).get('as_of')
    cutoff = pd.Timestamp(recorded or manifest['stages']['projection_review']['observed_at'])
    history, notes, points, _ = restore_research(files['nba_frozen_research.json'], pool, contest, daily, slate, cutoff)
    return slate, cutoff, contest, daily, pool, history, notes, points


def nov29_inputs(raw):
    with ZipFile(BytesIO(raw)) as archive:
        digests = json.loads(archive.read('manifest.json'))['sha256']

        def verified(name):
            data = archive.read(name)
            if sha256(data).hexdigest() != digests[name]:
                raise ValueError('Archived input hash mismatch')
            return data

        contest = verified('recovered/FanDuel-NBA-2026-11-29-137337-lineup-upload-template.csv')
        daily = verified('recovered/DAILY 3(7).csv')
        refresh = verified('recovered/Nov29_NBA_137337_1530_refresh.zip')
    pool, contest_id, _ = reconcile_exports(contest, daily)
    if contest_id != '137337' or len(pool) != 175:
        raise ValueError('Unexpected original November 29 contest')
    games = unique_index(pool[['team', 'game']].drop_duplicates(), 'team').game
    with ZipFile(BytesIO(refresh)) as capture:
        manifest = json.loads(capture.read('manifest.json'))
        cutoff = pd.Timestamp(manifest['as_of'])

        def records(filename):
            rows = pd.read_csv(capture.open(filename)).rename(columns={'name': 'player'})
            rows['team'] = rows.team.map(team_code)
            rows['game'] = rows.team.map(games)
            return rows.to_dict('records')

        provider_notes, provider_points = [], []
        for filename, time, source, column in [
            ('dff_1006.csv', '10:06', DFF, 'dff1006'),
            ('propsims_1453.csv', '14:53', PROPSIMS, 'ps1530'),
        ]:
            published = f'2026-11-29T{time}:00-05:00'
            for row in records(filename):
                # Original captured update times. The archive does not certify retrieval times.
                common = {name: row[name] for name in ('player', 'team', 'game')}
                common.update(source=source, observed_at=published, published_at=published,
                              projection_basis='unconditional')
                paired = row.get('ps_minutes')
                provider_points.append(dict(common, points=row[column], paired_minutes=paired))
                if paired is not None:
                    provider_notes.append(dict(common, independent_group='propsims', minutes=paired,
                                               official=False, status='', starter='', role=''))
        official = [dict(row, source=manifest['source_urls']['official'], independent_group='nba',
                         observed_at='2026-11-29T15:15:00-05:00', official=True, minutes=None,
                         starter='', role='') for row in records('official_1515.csv')]
    return (cutoff.date(), cutoff, contest, daily, pool, pd.DataFrame(columns=['player']),
            match_public(pool, official + provider_notes), match_public(pool, provider_points))


def outcomes(raw, slate, pool, cutoff):
    boxes = json.loads(raw)
    scope = set(pool.game.map(matchup_key))
    games = [matchup_key(game_matchup(box)) for box, _ in boxes]
    if cutoff.tzinfo is None or len(games) != len(set(games)) or not set(games) <= scope:
        raise ValueError('The archive requires unique matching finals and an aware pre-tip cutoff')
    for box, source in boxes:
        tip = pd.Timestamp(box['gameTimeUTC'])
        if (tip.tzinfo is None or tip <= cutoff or tip.tz_convert(ET).date() != slate
                or box['gameStatus'] != 3
                or not source.startswith('https://www.nba.com/game/')
                or not source.endswith(f"-{box['gameId']}/box-score")):
            raise ValueError('Unexpected final box provenance or pre-tip timing')
    result, finals = compare_results(pool, slate, boxes, {})
    return unique_index(result, 'fanduel_id'), finals


def summary(mask, candidate, baseline, actual):
    applied = candidate.fallback_projection_applied.eq(True) & mask
    played = actual.outcome.eq('Played')
    paired = applied & played & baseline.projected_fd_points.gt(0)
    error = pd.DataFrame({'reconstructed': candidate.adjusted_fd_points,
                          'original_daily': baseline.projected_fd_points,
                          'ordinary_review': baseline.adjusted_fd_points}).sub(actual.nba_fd_points, axis=0).loc[paired]
    solver_available = optimizer_pool_report(candidate).set_index('fanduel_id').solver_decision.eq('selectable')
    return {'withheld_contest_rows': int(mask.sum()), 'applied': int(applied.sum()),
            'unresolved_eligible': int((mask & candidate.eligible & ~candidate.adjusted_fd_points.gt(0)).sum()),
            'solver_selectable_fallbacks': int((applied & solver_available).sum()),
            'fallbacks_with_workload': int((applied & candidate.adjusted_minutes.gt(0)).sum()),
            'applied_outcomes': actual.outcome.loc[applied].value_counts().to_dict(),
            'method_counts': candidate.fallback_method.loc[applied].value_counts().to_dict(),
            'paired_actuals': len(error), 'mae': error.abs().mean().dropna().round(4).to_dict(),
            'bias': error.mean().dropna().round(4).to_dict()}


def replay(inputs, finals_raw):
    slate, cutoff, contest, daily, original, history, notes, points = inputs
    actual, finals = outcomes(finals_raw, slate, original, cutoff)

    def available_scores(pool):
        scored, _ = score_slate(pool, history, notes, points, cutoff)
        # The normal operator path leaves questionable players held by default.
        return unique_index(mark_conditional_pool(scored), 'fanduel_id', drop=False)

    baseline = available_scores(original)
    daily_rows = read_export(daily, {'player', 'minutes', 'fantasy'})
    daily_games = field(daily_rows, 'GameInfo', 'Game').map(game_code).map(matchup_key)
    games = baseline.game.map(matchup_key)
    result = {'contest_id': str(baseline.fanduel_id.iloc[0]).split('-')[0], 'cutoff': cutoff.isoformat(),
              'matched_final_games': len(finals), 'played_outcomes': int(actual.outcome.eq('Played').sum()),
              'original_daily_rows': len(daily_rows), 'cases': {}}
    for game in [None, *sorted(games.unique())]:
        withheld = (b'' if game is None else daily_rows.loc[daily_games.ne(game)].to_csv(index=False).encode())
        candidate_pool, _, _ = reconcile_exports(contest, withheld)
        candidate = available_scores(candidate_pool)
        if not candidate.index.equals(baseline.index):
            raise ValueError('The original contest identity ledger changed')
        mask = games.notna() if game is None else games.eq(game)
        applied = candidate.fallback_projection_applied.eq(True)
        if candidate.loc[mask, 'projected_fd_points'].notna().any():
            raise ValueError('The withheld DAILY values reached the scorer')
        # Compare adjustments where original DAILY remains usable, not rows that
        # lacked DAILY in both runs and can legitimately have their own fallback.
        untouched = ~mask & baseline.projected_fd_points.gt(0) & baseline.projected_minutes.gt(0)
        pd.testing.assert_series_equal(candidate.adjusted_fd_points.loc[untouched],
                                       baseline.adjusted_fd_points.loc[untouched])
        if candidate.loc[applied, 'adjusted_fd_points'].le(0).any():
            raise ValueError('A fallback selected an unusable point estimate')
        result['cases'][game or 'all_daily_withheld'] = summary(mask, candidate, baseline, actual)
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--frozen-checkpoint', type=Path)
    inputs.add_argument('--nov29-archive', type=Path)
    parser.add_argument('--final-boxes', required=True, type=Path)
    args = parser.parse_args()
    source = (args.frozen_checkpoint or args.nov29_archive).read_bytes()
    boxes = args.final_boxes.read_bytes()
    report = replay(frozen_inputs(source) if args.frozen_checkpoint else nov29_inputs(source), boxes)
    report['source_sha256'] = sha256(source).hexdigest()
    report['final_boxes_sha256'] = sha256(boxes).hexdigest()
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
