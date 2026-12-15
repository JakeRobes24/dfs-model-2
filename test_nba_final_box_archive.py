from datetime import date, datetime, timezone
from hashlib import sha256
import json
from zipfile import ZipFile

import pytest

from nba_final_box_archive import capture_final_archive
from nba_public_boxscores import played_stats
from test_nba_csv_pipeline_integration import synthetic_exports


def test_final_archive_keeps_verified_raw_bytes_and_accounts_for_unavailable_game(tmp_path, monkeypatch):
    final_url = 'https://www.nba.com/game/atl-vs-bos-0022600001/box-score'
    unavailable_url = 'https://www.nba.com/game/nyk-vs-chi-0022600002/box-score'
    day = date(2026, 12, 2)
    schedule_url = f'https://www.nba.com/games?date={day}'
    instant = datetime(2026, 12, 3, 4, tzinfo=timezone.utc)
    game = {'gameId': '0022600001', 'gameStatus': 3,
            'awayTeam': {'teamTricode': 'ATL'}, 'homeTeam': {'teamTricode': 'BOS'}}
    pages = {schedule_url: {'selectedDate': day.isoformat()}, final_url: {'game': game},
             unavailable_url: {'game': {'gameStatus': 2}}}
    raw = {url: b'<script id="__NEXT_DATA__">' + json.dumps({'props': {'pageProps': page}}).encode() + b'</script>'
           for url, page in pages.items()}

    def collect(requested_day, matchups, *, load_page):
        assert requested_day == day and matchups == {'ATL/BOS', 'CHI/NYK'}
        assert load_page(schedule_url) == pages[schedule_url]
        assert load_page(unavailable_url)['game']['gameStatus'] == 2
        return [(load_page(final_url)['game'], final_url)]

    output = tmp_path / 'private-final-boxes.zip'
    contest, _ = synthetic_exports()
    monkeypatch.setattr('nba_final_box_archive.collect_final_boxes', collect)
    receipt = capture_final_archive(contest, day, output, acquire=lambda url: (raw[url], instant))
    assert receipt['contest_sha256'] == sha256(contest).hexdigest()
    assert receipt['games']['CHI/NYK'] == {'status': 'unverified'}
    assert receipt['games']['ATL/BOS']['game_id'] == game['gameId']
    with ZipFile(output) as archive:
        assert json.loads(archive.read('official-final-box-receipt.json')) == receipt
        assert len(archive.namelist()) == 3
        for source in receipt['sources']:
            assert source['source'] != unavailable_url and source['retrieved_at'] == instant.isoformat()
            stored = archive.read(source['member'])
            assert stored == raw[source['source']] and sha256(stored).hexdigest() == source['sha256']


def test_secondary_box_requires_explicit_counting_statistics():
    labels = ['MIN', 'PTS', 'REB', 'AST', 'STL', 'BLK', 'TO']
    values = ['9:30', '0', '0', '0', '0', '0', '3']
    minutes, stats = played_stats(labels, values)
    assert minutes == 9.5 and stats['turnovers'] == 3 and stats['points'] == 0
    with pytest.raises(ValueError, match='Incomplete'):
        played_stats(labels[:-1], values[:-1])
    with pytest.raises(ValueError, match='Invalid'):
        played_stats(labels, [*values[:-1], 'NaN'])
