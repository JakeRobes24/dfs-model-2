from base64 import b64decode
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import pytest

from public_player_news import FEEDS, acquire_player_news, contest_name_hints


NOW = datetime(2026, 12, 4, 9, tzinfo=timezone.utc)


def item(sport, identifier, title, published):
    league = 'basketball' if sport == 'NBA' else 'football'
    return f'''<item><guid>{sport.lower()}{identifier}</guid><title>{title}</title>
        <link>https://www.rotowire.com//{league}/player/fixture-123</link>
        <pubDate>{published}</pubDate></item>'''


def rss(sport, *entries):
    return (f'<rss version="2.0"><channel><title>RotoWire.com Latest {sport} News</title>'
            f'{"".join(entries)}</channel></rss>').encode()


@pytest.mark.parametrize('sport', ('NBA', 'NFL'))
def test_publication_and_cache_preserve_their_own_clocks(sport):
    recent = item(sport, 1, 'Fixture Player: Game decision pending', 'Thu, 03 Dec 2026 9:44:00 PM PST')
    older = item(sport, 2, 'Another Player: Recap', 'Thu, 03 Dec 2026 1:00:00 PM PST')
    raw = rss(sport, recent, recent, older)

    def load(url):
        assert url == FEEDS[sport]
        return raw, '299'

    capture = acquire_player_news(sport, load=load, clock=lambda: NOW)
    assert capture['retrieved_at'] == NOW.isoformat()
    assert capture['raw_sha256'] == sha256(raw).hexdigest()
    assert b64decode(capture['raw_rss_b64'], validate=True) == raw
    assert capture['cache_age_seconds'] == 299
    assert capture['feed_entries'] == 3 and len(capture['items']) == 2
    row, previous = capture['items']
    assert row['published_at'] == '2026-12-04T05:44:00+00:00'
    assert row['publication_to_retrieval_seconds'] == 11760
    assert row['freshness'] == 'recent' and previous['freshness'] == 'older than six hours'
    assert 'official' not in row and 'fanduel_id' not in row and 'status' not in row
    assert contest_name_hints(capture, ['Fixture Player', 'Fixture Player']) == []
    assert contest_name_hints(capture, ['Fixture Player', 'Other Person']) == [row]


def test_conflicting_future_and_undated_headlines_abstain():
    date = 'Thu, 03 Dec 2026 9:44:00 PM PST'
    raw = rss('NBA', item('NBA', 1, 'Fixture Player: Game decision pending', date),
              item('NBA', 1, 'Fixture Player: Confirmed or corrected', date),
              item('NBA', 2, 'Fixture Player: Tomorrow', 'Fri, 04 Dec 2026 9:44:00 PM PST'),
              item('NBA', 3, 'Fixture Player: Team update', 'Thu, 03 Dec 2026 21:44:00'))
    result = acquire_player_news('NBA', load=lambda _: (raw, None), clock=lambda: NOW)
    assert result['items'] == [] and result['rejected_entries'] == 2
    assert result['conflicting_guids'] == ['nba1'] and result['cache_age_seconds'] is None
    with pytest.raises(ValueError, match='expected sport'):
        acquire_player_news('NFL', load=lambda _: (raw, None), clock=lambda: NOW)


def test_operator_refresh_reuses_same_minute_but_rechecks_the_next(monkeypatch):
    import public_player_news_ui

    calls = []
    monkeypatch.setattr(public_player_news_ui, 'acquire_player_news',
                        lambda sport: calls.append(sport) or {'capture': len(calls)})
    retrieve = public_player_news_ui.public_player_news
    retrieve.clear()
    try:
        assert retrieve('NBA', NOW) == retrieve('NBA', NOW) == ({'capture': 1}, None)
        assert retrieve('NBA', NOW + timedelta(minutes=1)) == ({'capture': 2}, None)
        assert retrieve('NFL', NOW) == ({'capture': 3}, None)
        assert calls == ['NBA', 'NBA', 'NFL']
    finally:
        retrieve.clear()
