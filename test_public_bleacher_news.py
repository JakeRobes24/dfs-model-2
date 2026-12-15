from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from hashlib import sha256
from xml.sax.saxutils import escape

import pytest

from public_bleacher_news import BLEACHER_REPORT_FEED, acquire_bleacher_news, bleacher_contest_hints


NOW = datetime(2026, 12, 11, 3, 30, tzinfo=timezone.utc)


def item(article, headline, *, category='NBA', when=None, url=None, summary='Verify the original report.'):
    url = url or f'https://bleacherreport.com/articles/{article}-example'
    when = when or format_datetime(NOW - timedelta(minutes=2))
    return f'''<item><title>{escape(headline)}</title><description>{escape(summary)}</description>
        <link>{url}</link><guid>{url}</guid><category>Reporter Byline</category><category>{category}</category>
        <pubDate>{when}</pubDate></item>'''


def feed(*items, title='Bleacher Report - Front Page'):
    return (f'<rss version="2.0"><channel><title>{title}</title><link>https://bleacherreport.com</link>'
            f'{"".join(items)}</channel></rss>').encode()


def parse(raw):
    def load(url):
        assert url == BLEACHER_REPORT_FEED
        return raw, '42'
    return acquire_bleacher_news(load=load, clock=lambda: NOW)


def test_filters_explicit_league_tags_and_preserves_observed_and_publisher_times():
    raw = feed(item(12345678, 'Nikola Jokic Injury Update'),
               item(12345679, 'NFL Player Ruled Out', category='NFL'),
               item(12345680, 'Nikola Jokic Injury Update', category='College Football'))
    capture = parse(raw)
    assert capture['raw_sha256'] == sha256(raw).hexdigest()
    assert capture['retrieved_at'] == NOW.isoformat() and capture['cache_age_seconds'] == 42
    assert capture['feed_entries'] == 3 and capture['sport_entries'] == {'NBA': 1, 'NFL': 1}
    assert not capture['independent_origin_verified']
    row = bleacher_contest_hints(capture, 'NBA', ['Nikola Jokić', 'Nikola Joe'])[0]
    assert row['players'] == ['Nikola Jokić'] and row['headline'] == 'Nikola Jokic Injury Update'
    assert row['publication_to_retrieval_seconds'] == 120
    assert not {'official', 'status', 'fanduel_id', 'minutes', 'points'} & set(row)
    assert not bleacher_contest_hints(capture, 'NFL', ['Nikola Jokić'])


def test_deduplicates_article_id_and_holds_conflicting_correction():
    original = item(12345678, 'First Player Reported Injured')
    duplicate = item(12345679, 'Second Player Injury Update')
    capture = parse(feed(original, duplicate, duplicate, item(12345678, 'First Player Not Injured')))
    assert capture['conflicting_guids'] == ['12345678']
    assert [row['record_id'] for row in capture['items']] == ['12345679']
    assert not bleacher_contest_hints(capture, 'NBA', ['Second Player', 'Second Player'])


def test_stale_future_wrong_origin_and_not_injured_are_handled_without_inferred_status():
    old = format_datetime(NOW - timedelta(hours=7))
    future = format_datetime(NOW + timedelta(minutes=1))
    raw = feed(item(12345678, 'First Player Injury Update', when=old),
               item(12345679, 'First Player Injury Update', when=future),
               item(12345680, 'First Player Injury Update', url='https://example.net/articles/12345680-example'),
               item(12345681, 'First Player Cannot Deny Injury Rumors'),
               item(12345682, 'First Player Records Season High'))
    capture = parse(raw)
    assert capture['rejected_entries'] == 2
    assert not bleacher_contest_hints(capture, 'NBA', ['First Player'], as_of=NOW - timedelta(seconds=1))
    matches = bleacher_contest_hints(capture, 'NBA', ['First Player', 'First Players'])
    assert [row['record_id'] for row in matches] == ['12345681']
    assert matches[0]['players'] == ['First Player'] and 'status' not in matches[0]


def test_empty_and_malformed_are_distinguished():
    assert parse(feed())['items'] == []
    with pytest.raises(ValueError, match='front page'):
        parse(feed(title='Other Feed'))
    with pytest.raises(ValueError, match='Unsupported'):
        parse(b'<!DOCTYPE rss>' + feed())


def test_owner_clearance_wording_matches_only_unambiguous_scoped_aliases():
    capture = parse(feed(item(12345678, 'Wemby, Harper Playing in Final')))
    names = ['Victor Wembanyama', 'Dylan Harper']
    row, = bleacher_contest_hints(capture, 'NBA', names)
    assert row['players'] == names and 'status' not in row
    row, = bleacher_contest_hints(capture, 'NBA', [*names, 'Ron Harper Jr.'])
    assert row['players'] == ['Victor Wembanyama']


def test_cross_process_capture_preserves_article_revisions_and_observation_clocks(tmp_path):
    clock = [NOW]
    headline = ['Victor Wembanyama Injury Update']
    calls = []

    def load(_):
        calls.append(headline[0])
        return feed(item(12345678, headline[0])), '12'

    def restarted():
        return acquire_bleacher_news(load=load, clock=lambda: clock[0], cache_dir=tmp_path)

    first = restarted()
    clock[0] += timedelta(minutes=5)
    assert restarted()['retrieved_at'] == first['retrieved_at'] and len(calls) == 1
    clock[0] += timedelta(minutes=5)
    headline[0] = 'Victor Wembanyama Cleared'
    second = restarted()
    updated, = second['revised_articles']
    assert updated['previous_observed_at'] == first['retrieved_at']
    assert updated['retrieved_at'] == second['retrieved_at']
    assert updated['published_at'] == first['items'][0]['published_at']
    assert updated['previous_raw_sha256'] != updated['raw_sha256']
