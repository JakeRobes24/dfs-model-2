"""Export privately recoverable raw NBA final boxes from the ordinary result collector."""
import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
from zipfile import ZIP_DEFLATED, ZipFile

from slate_replay_capture import build_replay_rows
from slate_results import compare_results

from slate_import import matchup_key, reconcile_exports
from slate_research import NBA_WEB, decode_nba_page, fetch
from slate_results import collect_final_boxes, game_matchup


def fetch_page(url):
    raw = fetch(url)
    return raw, datetime.now(timezone.utc)


def capture_final_archive(contest, day, destination, *, acquire=fetch_page):
    """Capture exact source bytes with a ledger for all original contest games."""
    pool, contest_id, _ = reconcile_exports(contest, b'')
    matchups = set(pool.game.map(matchup_key))
    captured = {}
    lock = Lock()

    def load_page(url):
        raw, retrieved = acquire(url)
        if retrieved.tzinfo is None or retrieved.utcoffset() is None:
            raise ValueError('Source retrieval time must include a timezone.')
        page = decode_nba_page(raw)
        digest = sha256(raw).hexdigest()
        with lock:
            captured[url] = raw, dict(source=url, retrieved_at=retrieved.isoformat(),
                                      sha256=digest, bytes=len(raw), member=f'raw/{digest}.html')
        return page

    schedule_url = f'{NBA_WEB}/games?date={day}'
    boxes = collect_final_boxes(day, matchups, load_page=load_page)
    outcomes = {matchup: {'status': 'unverified'} for matchup in sorted(matchups)}
    sources = {schedule_url}
    for game, source in boxes:
        outcomes[matchup_key(game_matchup(game))] = {
            'status': 'verified_final', 'game_id': str(game['gameId']),
            'away_home': game_matchup(game), 'source': source,
        }
        sources.add(source)
    receipt = dict(version=1, schema='nba-web-next-data', day=day.isoformat(), contest_id=contest_id,
                   contest_sha256=sha256(contest).hexdigest(), identities=len(pool), games=outcomes,
                   sources=[captured[url][1] for url in sorted(sources)])
    with ZipFile(destination, 'x', compression=ZIP_DEFLATED) as archive:
        written = set()
        for url in sorted(sources):
            raw, source = captured[url]
            member = source['member']
            if member not in written:
                archive.writestr(member, raw)
                written.add(member)
        archive.writestr('official-final-box-receipt.json', json.dumps(receipt, indent=2, sort_keys=True) + '\n')
    return receipt


def load_verified_final_boxes(contest, day, source):
    """Reparse the bounded exact official archive. Its coverage is independently verified."""
    pool, contest_id, _ = reconcile_exports(contest, b'')
    matchups = set(pool.game.map(matchup_key))
    with ZipFile(source) as archive:
        entries = archive.infolist()
        if (len(entries) != len({item.filename for item in entries})
                or sum(item.file_size for item in entries) > 48 * 1024 * 1024):
            raise ValueError('Invalid official final box archive size or members')
        receipt = json.loads(archive.read('official-final-box-receipt.json'))
        if (receipt.get('version'), receipt.get('schema'), receipt.get('day'), receipt.get('contest_id'),
                receipt.get('contest_sha256'), receipt.get('identities')) != (
                1, 'nba-web-next-data', day.isoformat(), contest_id, sha256(contest).hexdigest(), len(pool)):
            raise ValueError('Official finals do not match original contest and slate')
        if set(receipt['games']) != matchups:
            raise ValueError('Official final archive omits or adds a contest game')
        pages = {}
        for item in receipt['sources']:
            raw = archive.read(item['member'])
            clock = datetime.fromisoformat(item['retrieved_at'])
            if (item['source'] in pages or len(raw) != item['bytes'] or sha256(raw).hexdigest() != item['sha256']
                    or clock.tzinfo is None or item['member'] != f"raw/{item['sha256']}.html"):
                raise ValueError('Official final archive has invalid original bytes or provenance')
            pages[item['source']] = decode_nba_page(raw)
        def load(url):
            if url not in pages:
                raise ValueError('Missing original official source response')
            return pages[url]
        boxes = collect_final_boxes(day, matchups, load_page=load)
        verified = {matchup_key(game_matchup(game)): (str(game['gameId']), url) for game, url in boxes}
        if set(verified) != matchups or len(verified) != len(boxes) or any(
                receipt['games'][key].get('status') != 'verified_final'
                or identity != (receipt['games'][key].get('game_id'), receipt['games'][key].get('source'))
                for key, identity in verified.items()):
            raise ValueError('Original final boxes do not verify every exact contest game')
    return boxes


def replay_portable_checkpoint(checkpoint, finals):
    """Join a native pre-tip checkpoint to authentic final boxes using the ordinary learner format."""
    from io import BytesIO
    import pandas as pd
    from slate_execution import unpack

    manifest, files = unpack(checkpoint)
    if manifest['sport'] != 'NBA' or 'nba_pre_tip_training_pool.csv' not in files:
        raise ValueError('Checkpoint lacks an original NBA pre-tip training pool')
    day = date.fromisoformat(manifest['slate_date'])
    contest, daily = files['contest.csv'], files['daily.csv']
    original, contest_id, _ = reconcile_exports(contest, daily)
    pool = pd.read_csv(BytesIO(files['nba_pre_tip_training_pool.csv']), dtype={'fanduel_id': str})
    scope = ['fanduel_id', 'team', 'game', 'salary']
    if (contest_id != manifest['contest_id'] or not pool.fanduel_id.is_unique
            or not original[scope].set_index('fanduel_id').sort_index().equals(
                pool[scope].set_index('fanduel_id').sort_index())
            or not pool.replay_contest_sha256.eq(sha256(contest).hexdigest()).all()
            or not pool.replay_daily_sha256.eq(sha256(daily).hexdigest()).all()):
        raise ValueError('Frozen training pool does not match exact original inputs and identities')
    boxes = load_verified_final_boxes(contest, day, finals)
    results, verified = compare_results(pool, day, boxes, {})
    if verified != set(original.game.map(matchup_key)):
        raise ValueError('Official results do not verify every original contest game')
    return build_replay_rows(pool, results, day)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contest', type=Path, required=True, help='Exact original FanDuel player list.')
    parser.add_argument('--day', type=date.fromisoformat, required=True, help='Slate date in Eastern time.')
    parser.add_argument('--output', type=Path, required=True, help='New ZIP path in private storage.')
    args = parser.parse_args()
    result = capture_final_archive(args.contest.read_bytes(), args.day, args.output)
    verified = sum(game['status'] == 'verified_final' for game in result['games'].values())
    print(f'{verified}/{len(result["games"])} official final boxes archived. See ZIP receipt for coverage.')
