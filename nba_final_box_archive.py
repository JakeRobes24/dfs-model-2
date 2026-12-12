"""Export privately recoverable raw NBA final boxes from the ordinary result collector."""
import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Lock
from zipfile import ZIP_DEFLATED, ZipFile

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


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contest', type=Path, required=True, help='Exact original FanDuel player list.')
    parser.add_argument('--day', type=date.fromisoformat, required=True, help='Slate date in Eastern time.')
    parser.add_argument('--output', type=Path, required=True, help='New ZIP path in private storage.')
    args = parser.parse_args()
    result = capture_final_archive(args.contest.read_bytes(), args.day, args.output)
    verified = sum(game['status'] == 'verified_final' for game in result['games'].values())
    print(f'{verified}/{len(result["games"])} official final boxes archived. See ZIP receipt for coverage.')
