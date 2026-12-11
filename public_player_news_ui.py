"""The same on-demand player news review in both sports."""
from datetime import timedelta
import json

import streamlit as st

from nba_distribution_review import timestamp
from public_player_news import acquire_player_news, contest_name_hints
from slate_execution_ui import save_stage
from slate_research import public_source_failure


def news_artifact(sport):
    return f'{sport.lower()}_public_player_news.json'


@st.cache_data(ttl=75, max_entries=6, show_spinner=False)
def public_player_news(sport, minute):
    """Share the same operator-request window for each sport across sessions."""
    try:
        return acquire_player_news(sport), None
    except (OSError, ValueError) as exc:
        return None, public_source_failure(exc)


def render_public_player_news(sport, slate, now, contest_sha256, names):
    artifact = news_artifact(sport)
    manifest, files = st.session_state[f'{sport.lower()}_execution']
    with st.expander('Breaking player news'):
        st.caption('RotoWire’s recent headlines offer leads for review. Verify status with the team or league before changing availability.')
        try:
            packet = json.loads(files.get(artifact, b'null'))
            if packet is not None and (packet['contest_sha256'], packet['slate_date'], packet['sport']) != (
                    contest_sha256, slate.isoformat(), sport):
                raise ValueError('Saved player news scope mismatch.')
            if packet is not None:
                received = timestamp(packet.get('retrieved_at'))
                if received is None or received > now:
                    raise ValueError('Saved player news has an invalid retrieval clock.')
        except (ValueError, TypeError, KeyError):
            st.warning('Saved player news could not be read for this contest.')
            packet = None
        if st.button('Check public player news', disabled=slate != now.date(), key=artifact):
            capture, failure = public_player_news(sport, now.replace(second=0, microsecond=0))
            if failure:
                st.warning(failure)
            else:
                packet = dict(capture, contest_sha256=contest_sha256, slate_date=slate.isoformat())
                stage = manifest['stages'].get('final_availability', {})
                save_stage(sport, 'final_availability', stage.get('status', 'partial'),
                           {artifact: json.dumps(packet, sort_keys=True).encode()},
                           stage.get('detail', 'Player news saved for review. Official availability requires verification.'),
                           retain=tuple(stage.get('evidence', {})))
        if packet is None:
            return
        received = timestamp(packet['retrieved_at'])
        # A request initiated in this run may finish after the page's initial clock.
        if received is not None and received < now - timedelta(minutes=10):
            st.warning('Saved news check is more than 10 minutes old.')
        age = packet.get('cache_age_seconds')
        cache = f' · HTTP cache age {age}s' if age is not None else ''
        st.caption(f"Retrieved {packet['retrieved_at']}{cache} · {packet['feed_entries']} feed items · partial league coverage")
        matched = contest_name_hints(packet, names)
        if not matched:
            st.caption('No headlines in this capture matched a unique contest name.')
        for row in matched:
            st.text(f"{row['headline']} · {row['published_at']} · {row['freshness']}")
        st.download_button('Download saved news check', json.dumps(packet, sort_keys=True), artifact,
                           'application/json', on_click='ignore')
