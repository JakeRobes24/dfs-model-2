"""Contest-bound operator observations, kept separate from league status."""
from base64 import b64decode
from hashlib import sha256
import json

import pandas as pd

from evidence import publication_times
from model import norm
from prelock import OFFICIAL_OUT, OFFICIAL_STATUS
from slate_import import game_code, matchup_key, team_code


ARTIFACT = 'nba_reviewed_availability_upload.json'
AUDIT = 'nba_reviewed_availability_audit.csv'
MAX_BYTES = 2 * 1024 * 1024


def availability_widget_key(contest):
    return 'nba_reviewed_availability_' + sha256(contest).hexdigest()


def read_availability(raw, contest, daily, slate):
    if len(raw) > MAX_BYTES:
        raise ValueError('Reviewed availability packet exceeds 2 MiB.')
    packet = json.loads(raw)
    validate_scope(packet, contest, daily, slate)
    return packet


def validate_scope(packet, contest, daily, slate):
    if not isinstance(packet, dict) or (packet.get('version'), packet.get('slate_date'),
            packet.get('contest_sha256'), packet.get('daily_sha256')) != (
            1, slate.isoformat(), sha256(contest).hexdigest(), sha256(daily).hexdigest()):
        raise ValueError('Reviewed availability requires the exact slate and original CSVs.')


def apply_availability(scored, official_audit, packet, slate, as_of, include_questionable):
    """An operator observation can flag a conflict, never confer official clearance."""
    captures, rows = packet.get('captures'), packet.get('records')
    if not isinstance(captures, dict) or not isinstance(rows, list) or not rows:
        raise ValueError('Reviewed availability requires records and their original captures.')
    for digest, encoded in captures.items():
        if not isinstance(encoded, str):
            raise ValueError('Reviewed availability captures need base64 original bytes.')
        try:
            raw = b64decode(encoded, validate=True)
        except ValueError as exc:
            raise ValueError('Invalid original capture encoding.') from exc
        if not raw or sha256(raw).hexdigest() != digest:
            raise ValueError('Original availability capture hash mismatch.')
    identities = scored.set_index('fanduel_id')
    cutoff = pd.Timestamp(as_of)
    if pd.isna(cutoff) or cutoff.tzinfo is None:
        raise ValueError('Reviewed availability needs an aware execution cutoff.')
    league = official_audit.loc[official_audit.review.eq('Reviewed') & official_audit.official
                                & official_audit.status.str.casefold().isin(OFFICIAL_STATUS)]
    latest_league = league.groupby('fanduel_id').observed_at.max()
    audit, candidates, seen = [], {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get('official', False) is not False or any(
                not isinstance(row.get(key), str) or not row[key].strip() for key in
                ('fanduel_id', 'player', 'team', 'game', 'status', 'source', 'review_reason', 'capture_sha256')):
            raise ValueError('Each operator observation needs identity, source and review reason.')
        pid, digest = row['fanduel_id'], row['capture_sha256']
        status = row['status'].strip().casefold()
        if pid not in identities.index or digest not in captures or status not in OFFICIAL_STATUS:
            raise ValueError('Unknown contest player, source capture or reported availability status.')
        original = identities.loc[pid]
        if (norm(row['player']) != norm(original.fanduel_name) or team_code(row['team']) != original.team
                or matchup_key(game_code(row['game'])) != matchup_key(original.game)):
            raise ValueError('Reviewed availability identity disagrees with the original contest.')
        published, observed, retrieved = publication_times(pd.Series([
            row.get('published_at'), row.get('observed_at'), row.get('retrieved_at')]))
        if (pd.isna(observed) or pd.isna(retrieved) or observed > retrieved
                or (row.get('published_at') and (pd.isna(published) or published > observed))):
            raise ValueError('Reviewed availability needs valid, ordered observation and retrieval clocks.')
        clock = observed if pd.isna(published) else published
        key = (pid, digest, clock, status)
        if key in seen:
            raise ValueError('Duplicate reviewed availability observation.')
        seen.add(key)
        official = original.prelock_status
        reason = 'Advisory only'
        if retrieved > cutoff:
            reason = 'Retrieved after execution cutoff'
        elif clock.tz_convert('America/New_York').date() != slate or clock < cutoff - pd.Timedelta(hours=6):
            reason = 'Stale or different slate date'
        elif pid in latest_league.index and latest_league[pid] >= clock:
            reason = 'Superseded by an official update'
        elif official in OFFICIAL_OUT or not original.eligible:
            reason = 'Existing ineligibility remains in force'
        else:
            candidates.setdefault(pid, []).append((clock, status, len(audit)))
        audit.append(dict(row, official=False, status=status, official_status=official, disposition=reason))

    result = scored.copy()
    result['reviewed_availability_condition'] = ''
    for pid, records in candidates.items():
        latest = max(clock for clock, _, _ in records)
        statuses = {status for clock, status, _ in records if clock == latest}
        official = identities.at[pid, 'prelock_status']
        possible = {'available', 'probable'}
        adverse = OFFICIAL_OUT | {'doubtful', 'questionable'}
        conflict = (official in adverse and bool(statuses & possible)
                    or official in possible and bool(statuses & adverse)
                    or bool(statuses & adverse) and bool(statuses & possible)
                    or not official and bool(statuses & adverse))
        for clock, _, index in records:
            if clock < latest:
                audit[index]['disposition'] = 'Superseded operator observation'
            elif conflict:
                audit[index]['disposition'] = 'Unresolved availability conflict'
        if conflict:
            match = result.fanduel_id.eq(pid)
            result.loc[match, 'reviewed_availability_condition'] = 'Unresolved availability conflict'
            result.loc[match, 'research_attention'] += ' Availability evidence conflicts with the current review.'
            if not include_questionable:
                result.loc[match, 'questionable_hold'] = True
    return result, pd.DataFrame(audit)
