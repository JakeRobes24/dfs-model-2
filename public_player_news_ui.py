"""The same on-demand player news review in both sports."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json

import streamlit as st

from nba_distribution_review import timestamp
from public_bleacher_news import acquire_bleacher_news, bleacher_contest_hints
from public_player_news import acquire_player_news, contest_name_hints
from public_sleeper import acquire_sleeper, contest_sleeper_hints
from slate_execution_ui import save_stage
from slate_research import public_source_failure


def news_artifact(sport):
    return f'{sport.lower()}_public_player_news.json'


def supplemental_news_artifact(sport):
    return f'{sport.lower()}_supplemental_player_news.json'


@st.cache_data(ttl=75, max_entries=6, show_spinner=False)
def public_player_news(sport, minute):
    """Share the same operator-request window for each sport across sessions."""
    try:
        return acquire_player_news(sport), None
    except (OSError, ValueError) as exc:
        return None, public_source_failure(exc)


@st.cache_data(ttl=600, max_entries=1, show_spinner=False)
def _bleacher_news():
    return _capture(acquire_bleacher_news)


def _capture(loader, *args):
    try:
        return loader(*args), None
    except (OSError, ValueError) as exc:
        return None, public_source_failure(exc)


def _supplemental_attempts(sport):
    # The front-page RSS is the same capture for both sports.
    with ThreadPoolExecutor(max_workers=2) as workers:
        bleacher = workers.submit(_bleacher_news)
        sleeper = workers.submit(_capture, acquire_sleeper, sport)
        return {'Bleacher Report': bleacher.result(), 'Sleeper': sleeper.result()}


def _saved_news(files, artifact, scope, now, clock_key='retrieved_at'):
    packet = json.loads(files.get(artifact, b'null'))
    if packet is None:
        return None
    received = timestamp(packet[clock_key])
    if received is None or received > now or any(packet[key] != value for key, value in scope.items()):
        raise ValueError('Saved news scope or clock mismatch.')
    if clock_key == 'checked_at':
        providers = packet['providers']
        if not isinstance(providers, dict) or any(
                not isinstance(entry, dict) for entry in providers.values()):
            raise ValueError('Saved news providers could not be read.')
    return packet


def render_public_player_news(sport, slate, now, contest_sha256, contest_rows):
    artifact = news_artifact(sport)
    supplemental = supplemental_news_artifact(sport)
    manifest, files = st.session_state[f'{sport.lower()}_execution']
    scope = dict(contest_sha256=contest_sha256, slate_date=slate.isoformat(), sport=sport)
    contest_rows = list(contest_rows)
    names = [row['player'] for row in contest_rows]
    today = slate == now.date()

    def load_saved(name, clock_key='retrieved_at'):
        try:
            return _saved_news(files, name, scope, now, clock_key)
        except (ValueError, TypeError, KeyError):
            st.warning('Saved player news could not be read for this contest.')
            return None

    def save_news(name, packet):
        stage_name = 'preservation' if name == supplemental else 'final_availability'
        stage = manifest['stages'].get(stage_name, {})
        save_stage(sport, stage_name, stage.get('status', 'partial'),
                   {name: json.dumps(packet, sort_keys=True).encode()},
                   stage.get('detail', 'Player news saved for review. Official availability requires verification.'),
                   retain=tuple(stage.get('evidence', {})))

    with st.expander('Breaking player news'):
        st.caption('Verify player availability with the team or league. Headlines and trends are advisory.')
        packet = load_saved(artifact)
        if st.button('Check RotoWire player news', disabled=not today, key=artifact):
            capture, failure = public_player_news(sport, now.replace(second=0, microsecond=0))
            if failure:
                st.warning(failure)
            else:
                packet = dict(capture, **scope)
                save_news(artifact, packet)
        if packet is not None:
            received = timestamp(packet['retrieved_at'])
            if received < now - timedelta(minutes=10):
                st.warning('The saved RotoWire check is over 10 minutes old.')
            age = packet.get('cache_age_seconds')
            cache = f' · HTTP cache age {age}s' if age is not None else ''
            st.caption(f"RotoWire · Retrieved {packet['retrieved_at']}{cache} · {packet['feed_entries']} feed items")
            matched = contest_name_hints(packet, names)
            if not matched:
                st.caption('No RotoWire headline matched a unique contest name.')
            for row in matched:
                st.text(f"{row['headline']} · {row['published_at']} · {row['freshness']}")
            st.download_button('Download RotoWire check', json.dumps(packet, sort_keys=True), artifact,
                               'application/json', on_click='ignore')

        more = load_saved(supplemental, 'checked_at')
        cutoff = now
        if st.button('Check Bleacher Report and Sleeper', disabled=not today, key=supplemental):
            attempts = _supplemental_attempts(sport)
            previous = more['providers'] if more is not None else {}
            providers = {}
            for name, (capture, failure) in attempts.items():
                providers[name] = dict(capture=capture if failure is None else previous.get(name, {}).get('capture'),
                                       failure=failure)
            cutoff = datetime.now(timezone.utc)
            more = dict(**scope, checked_at=cutoff.isoformat(), providers=providers)
            save_news(supplemental, more)
        if more is not None:
            _render_supplemental(more, sport, cutoff, names, contest_rows)
            st.download_button('Download Bleacher Report and Sleeper check', json.dumps(more, sort_keys=True),
                               supplemental, 'application/json', on_click='ignore')
        if sport == 'NBA':
            return st.button('Check official NBA reports and refresh projections',
                             disabled=not today, key='nba_news_official_refresh')
        st.caption('Confirm NFL availability in the official roster review before refreshing lineups.')
        return False


def _render_supplemental(packet, sport, cutoff, names, contest_rows):
    for name, entry in packet['providers'].items():
        if entry.get('failure'):
            st.warning(f"{name} · {entry['failure']}")
        capture = entry.get('capture')
        if capture is None:
            continue
        if not isinstance(capture, dict):
            st.warning(f'The saved {name} capture could not be read.')
            continue
        received = timestamp(capture.get('retrieved_at'))
        if received is not None and received > cutoff:
            st.warning(f'The saved {name} capture is after the review cutoff.')
            continue
        if received is not None:
            st.caption(f"{name} retrieved {capture['retrieved_at']}")
            if received < cutoff - timedelta(minutes=15):
                st.warning(f'The saved {name} check is over 15 minutes old.')
        try:
            if name == 'Bleacher Report':
                attempt = capture.get('latest_attempt', {})
                if attempt.get('outcome') not in (None, 'captured'):
                    st.warning(f"Bleacher Report latest check · {attempt.get('reason', attempt['outcome'])}")
                matches = bleacher_contest_hints(capture, sport, names, as_of=cutoff)
                st.caption(f'{name} · {len(matches)} recent headlines matched to unique contest names')
                for row in matches[:10]:
                    st.text(f"{row['headline']} · {row['published_at']}")
            elif name == 'Sleeper':
                if any((stamp := timestamp(attempt.get('retrieved_at'))) is not None and stamp > cutoff
                       for attempt in capture['sources'].values()):
                    st.warning('A saved Sleeper response is after the review cutoff.')
                    continue
                for endpoint, attempt in capture['sources'].items():
                    if attempt['outcome'] == 'unavailable':
                        st.warning(f"Sleeper {endpoint} · {attempt['reason']}")
                    elif (latest := attempt.get('latest_attempt', {})).get('outcome') not in (None, 'captured'):
                        st.warning(f"Sleeper {endpoint} latest check · {latest.get('reason', latest['outcome'])}")
                matches = contest_sleeper_hints(capture, contest_rows, as_of=cutoff)
                st.caption(f"{capture['attribution']} · {len(matches)} name and team matches")
                for row in matches[:10]:
                    st.text(row['headline'])
        except (AttributeError, KeyError, TypeError, ValueError):
            st.warning(f'The saved {name} capture could not be read.')
