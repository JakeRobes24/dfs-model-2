"""Recover the reviewed November 30 NBA outcome ledger from the exact handoff."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from slate_import import reconcile_exports, team_code
from slate_results import SCORE_WEIGHTS

DATE = '2026-11-30'
CONTEST = '137373'
INPUT_HASHES = {
    'contest': 'ef170588ac0351793cfd97929bcdd8b0f7093cf06c7871cb59a9800eacdfc6be',
    'daily': '76d97cc3260f65fb43c4b91938d9ca67420ac68ec9fd049a4e4a73ffe9e93a57',
    'ledger': 'ecd159be241b3dd7baf5ceebf62c0c27d1946fe7928a8edc5d57a8ddcfdd5868',
    'archive': '379e1df457a0bd7e07a5225bfb28d245750ae231db00f3137a776cc576da629c',
    'corrections': '301309e3dfe086c5510fabd86be8196b421d682990202969159474b8d7b30896',
}
BOX_ASSET = 'player_box_2027.csv'


def recover_nov30_outcomes(contest_raw, daily_raw, ledger_raw, archive_raw, corrections_raw):
    """Return the established slate_results columns with exact archived lineage."""
    originals = (contest_raw, daily_raw, ledger_raw, archive_raw, corrections_raw)
    if any(sha256(raw).hexdigest() != INPUT_HASHES[key] for key, raw in zip(INPUT_HASHES, originals)):
        raise ValueError('November 30 recovery requires the exact recorded NBA handoff files')
    pool, contest, _ = reconcile_exports(contest_raw, daily_raw)
    ledger = pd.read_csv(BytesIO(ledger_raw), dtype={'Id': str, 'game_id': 'Int64', 'espn_id': 'Int64'})
    ledger = ledger.set_index('Id', verify_integrity=True)
    if str(contest) != CONTEST or len(pool) != 211 or set(pool.fanduel_id) != set(ledger.index):
        raise ValueError('November 30 archive does not match every original contest ID')
    if ledger.outcome.value_counts().to_dict() != {'played': 125, 'DNP': 31, 'unresolved': 55}:
        raise ValueError('November 30 outcome coverage differs from the reviewed ledger')
    with ZipFile(BytesIO(archive_raw)) as archive:
        provenance = json.loads(archive.read('summary.json'))['provenance'][BOX_ASSET]
        raw = archive.read(BOX_ASSET)
        if sha256(raw).hexdigest() != provenance['sha256']:
            raise ValueError('November 30 outcome archive asset fingerprint mismatch')
        box = pd.read_csv(BytesIO(raw), dtype={'game_id': 'Int64', 'athlete_id': 'Int64'})
    correction = pd.read_csv(BytesIO(corrections_raw), dtype={'Id': str}).set_index('Id', verify_integrity=True)
    box = box[box.season_type.eq(2) & box.game_date.eq(DATE)].set_index(
        ['game_id', 'athlete_id'], verify_integrity=True)
    rows = []
    for player in pool.itertuples():
        old = ledger.loc[player.fanduel_id]
        result = {
            'fanduel_id': player.fanduel_id, 'fanduel_name': player.fanduel_name, 'team': player.team,
            'game': player.game, 'slate_date': DATE, 'outcome': 'Needs review', 'nba_source': '',
            'nba_fd_points': None, 'nba_actual_minutes': None, 'recorded_fd_points': old.contest_actual,
            'actual_comparison': '', 'box_fd_uncorrected': None, 'box_source': '', 'official_correction': '',
            'identity_method': None, 'archive_athlete_id': None, 'archive_game_id': None,
            'box_retrieved_at': None, 'box_sha256': None, 'ledger_reason': old.reason,
            'outcome_reason': 'No verified exact final outcome',
            **{'nba_' + field: None for field in SCORE_WEIGHTS},
        }
        rows.append(result)
        if old.outcome == 'unresolved':
            continue
        stats = box.loc[(old.game_id, old.espn_id)]
        opponent = next(team for team in player.game.split('@') if team != player.team)
        if (team_code(stats.team_abbreviation) != player.team
                or team_code(stats.opponent_team_abbreviation) != opponent
                or stats.athlete_display_name != old.source_name):
            raise ValueError('Recovered box identity differs from the reviewed ledger')
        result.update(nba_source=provenance['url'], box_source=provenance['url'],
                      box_retrieved_at=provenance['observed_at'], box_sha256=provenance['sha256'],
                      identity_method=old.identity, archive_athlete_id=int(old.espn_id),
                      archive_game_id=int(old.game_id))
        if old.outcome == 'DNP':
            if not stats.did_not_play or (pd.notna(stats.minutes) and stats.minutes != 0):
                raise ValueError('Archived DNP lacks explicit nonparticipation evidence')
            result['outcome'] = 'Did not play'
            result['outcome_reason'] = 'Explicit DNP in the archived final box'
            continue
        if not old.grade_ok or stats.did_not_play or not stats.minutes > 0:
            raise ValueError('Archived played outcome has unresolved evidence')
        source = {'reboundsTotal': 'rebounds'}
        counts = {field: int(stats[source.get(field, field)]) for field in SCORE_WEIGHTS}
        box_fd = sum(counts[field] * w for field, w in SCORE_WEIGHTS.items()) / 10
        if not np.isclose(box_fd, old.box_fd_uncorrected, rtol=0, atol=1e-8):
            raise ValueError('Archived box score differs from the preserved result')
        result['box_fd_uncorrected'] = box_fd
        result['box_minutes_uncorrected'] = float(stats.minutes)
        minutes = float(stats.minutes)
        if player.fanduel_id in correction.index:
            official = correction.loc[player.fanduel_id]
            if ((official.day, official.Game, official.player) != (DATE, player.game, player.fanduel_name)
                    or official.url != old.official_url or abs(box_fd - old.contest_actual) <= .05):
                raise ValueError('Official correction does not resolve the archived player disagreement')
            counts = {field: int(official[source.get(field, field)]) for field in SCORE_WEIGHTS}
            minutes = sum(float(value) / 60**i for i, value in enumerate(official.MIN.split(':')))
            result.update(nba_source=official.url, official_correction=official.url)
        score = sum(counts[field] * w for field, w in SCORE_WEIGHTS.items()) / 10
        if not np.isclose(score, old.actual_fd, rtol=0, atol=1e-8) or not np.isclose(
                minutes, old.actual_minutes, rtol=0, atol=1e-8):
            raise ValueError('Recovered score or minutes differ from the reviewed outcome')
        result.update(outcome='Played', nba_fd_points=score, nba_actual_minutes=minutes,
                      outcome_reason=('Official final gamebook resolves the archived disagreement'
                                      if result['official_correction'] else 'Exact archived final box match'),
                      **{'nba_' + field: value for field, value in counts.items()})
        if pd.notna(old.contest_actual):
            result['actual_comparison'] = 'Agrees' if abs(score - old.contest_actual) <= .05 else 'Differs'
    frame = pd.DataFrame(rows)
    for field in ('archive_athlete_id', 'archive_game_id'):
        frame[field] = frame[field].astype('Int64')
    return frame


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in (*INPUT_HASHES, 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    result = recover_nov30_outcomes(*(getattr(args, key).read_bytes() for key in INPUT_HASHES))
    result.to_csv(args.output, index=False)


if __name__ == '__main__':
    main()
