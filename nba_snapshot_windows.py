"""Observed changes, not provider publication timestamps. Free permitted capture only.

A changed value is evidence of what a client observed, not proof of when a
provider recalculated it. The lower observation bound is used conservatively
only after explicit role/lineage/cache review. No automatic scoring admission.
"""
from collections import Counter, defaultdict
from hashlib import sha256
from base64 import b64decode
import math
import re
import pandas as pd
from evidence import publication_times
from nba_reference_intake import METRICS

MAX_GAP = pd.Timedelta(minutes=60)  # 30-minute checkpoints, bounded jitter
MAX_AGE = pd.Timedelta(hours=6)
MAX_LAST_SEEN_AGE = pd.Timedelta(minutes=45)
MAX_CAPTURE_BYTES = 6*1024*1024
SNAPSHOT_METRICS = METRICS | {
    'NBA House': {'minutes': 'minutes'},
    'RotoWire': {'minutes': 'minutes'},
}


def stamp(value):
    return publication_times(pd.Series([value])).iloc[0]


def verified_bytes(capture, slate, cutoff):
    if not isinstance(capture,dict) or capture.get('slate_date')!=slate.isoformat(): return None
    seen=stamp(capture.get('retrieved_at'))
    if pd.isna(seen) or seen>cutoff or seen.tz_convert('America/New_York').date()!=slate: return None
    try:
        enc=capture['payload_b64']
        if not isinstance(enc,str) or len(enc)>MAX_CAPTURE_BYTES*4//3+4:return None
        raw=b64decode(enc,validate=True)
        if not raw or len(raw)>MAX_CAPTURE_BYTES or sha256(raw).hexdigest()!=capture['sha256']:return None
        return raw
    except (ValueError,KeyError,TypeError):return None


def board_snapshots(references,captures):
    """Capture events are keyed by URL + retrieval + digest, not digest alone."""
    events=[]
    for provider in METRICS:
        board=references.get(provider,([],None))[0] or []
        groups=defaultdict(list)
        for row in board:
            meta=row.get('numerical_capture') or {}
            h=meta.get('sha256');raw=captures.get(h)
            if raw and all(raw.get(k)==meta.get(k) for k in ('url','sha256','retrieved_at','slate_date')):
                groups[(meta['url'],meta['retrieved_at'],h)].append(row)
        for (_,_,h),rows in groups.items():events.append(dict(provider=provider,capture=captures[h],rows=rows))
    return events


def workload_snapshots(notes, captures):
    """Bridge dated minutes to reviewed observation windows from original bytes."""
    from slate_research import NBA_HOUSE, RW_MINUTES

    providers = {NBA_HOUSE: 'NBA House', RW_MINUTES: 'RotoWire'}
    groups = defaultdict(list)
    for row in notes:
        provider = providers.get(row.get('source'))
        meta = row.get('numerical_capture') or {}
        raw = captures.get(meta.get('sha256'))
        if provider and raw and all(raw.get(key) == meta.get(key) for key in
                                    ('url', 'sha256', 'retrieved_at', 'slate_date')):
            groups[(provider, meta['sha256'])].append(row)
    return [dict(provider=provider, capture=captures[token], rows=rows)
            for (provider, token), rows in groups.items()]


def event_key(event):
    c=event['capture'];return (event['provider'],c.get('url'),c.get('retrieved_at'),c.get('sha256'))


def merge_history(history, current, slate, cutoff):
    """Keep repeated identical bytes at distinct retrievals; never silently roll back."""
    if not isinstance(history,list): raise ValueError('Invalid snapshot history')
    unique={}
    for event in history+current:
        if not isinstance(event,dict) or event.get('provider') not in SNAPSHOT_METRICS or not isinstance(event.get('capture'),dict) or not isinstance(event.get('rows'),list):raise ValueError('Invalid snapshot event')
        if not verified_bytes(event['capture'],slate,cutoff):raise ValueError('Snapshot date, time or raw hash mismatch')
        k=event_key(event)
        if k in unique and unique[k]!=event:raise ValueError('Conflicting same-capture event')
        unique[k]=event
    # Keep all observations for same slate, bounded to prevent unbounded packet growth.
    if len(unique)>240:raise ValueError('Snapshot event limit; archive separately before continuation')
    return sorted(unique.values(),key=lambda e:(e['provider'],e['capture']['url'],stamp(e['capture']['retrieved_at']),e['capture']['sha256']))


def _parsed(event,pool,slate,cutoff):
    from slate_research import (LINEUPEXPERTS_TODAY, NBA_HOUSE, RW_MINUTES, match_public,
                                parse_lineupexperts_reference, parse_nba_house_minutes,
                                parse_rotowire_minutes)
    from matchwiz_reference import MATCHWIZ, parse_matchwiz

    c=event['capture']; raw=verified_bytes(c,slate,cutoff); provider=event['provider']
    if raw is None:return {},False
    exact_reparse = True
    try:
        if provider == 'LineupExperts' and c['url'] == LINEUPEXPERTS_TODAY:
            rows = parse_lineupexperts_reference(raw, slate)
        elif provider == 'NBA House' and c['url'] == f'{NBA_HOUSE}/{slate.isoformat()}':
            rows = parse_nba_house_minutes(raw, slate, stamp(c['retrieved_at']))
        elif provider == 'RotoWire' and c['url'] == RW_MINUTES:
            games_by_team = {team: games.iloc[0] for team, games in pool.groupby('team').game
                             if games.nunique() == 1}
            rows, exact_reparse = parse_rotowire_minutes(raw, slate, games_by_team)
        elif provider == 'MatchWiz' and c['url'] == MATCHWIZ:
            rows = parse_matchwiz(raw, slate, stamp(c['retrieved_at']))
        else:
            # Other forecasts stay at observed-reference status.
            rows, exact_reparse = event['rows'], False
    except (ValueError, TypeError, KeyError, IndexError):
        return {}, False
    matched=match_public(pool,rows,slate=slate);counts=Counter(r['fanduel_id'] for r in matched)
    vals={}
    for r in matched:
        pid=r['fanduel_id']
        if counts[pid]!=1:continue
        for field,metric in SNAPSHOT_METRICS[provider].items():
            v=r.get(field)
            if isinstance(v,bool):continue
            try:v=float(v)
            except (ValueError,TypeError):continue
            if not math.isfinite(v) or v<0 or v>(48 if metric=='minutes' else 150):continue
            basis = (r.get('projection_basis', 'unknown'), r.get('conditional_on_playing'),
                     r.get('reference_salary'), r.get('role') or r.get('reference_role'),
                     r.get('provider_player_id'))
            vals[(pid,metric)]=(v,basis)
    return vals,exact_reparse


def snapshot_windows(history,current,pool,slate,cutoff):
    """Return latest per-player/metric interval, never a fabricated publication.

    Missing/ambiguous rows, role-basis changes, gaps, out-of-order same-time
    captures and A->B->A reversals are conservative holds. An unchanged
    observation extends last seen, not the lower bound of its update window.
    """
    cutoff=pd.Timestamp(cutoff);active={event_key(e) for e in current}; groups=defaultdict(list)
    for e in history:groups[(e['provider'],e['capture']['url'])].append(e)
    output=[]
    for (provider,url),events in groups.items():
        events.sort(key=lambda e:stamp(e['capture']['retrieved_at']))
        times=[stamp(e['capture']['retrieved_at']) for e in events]
        maps=[_parsed(e,pool,slate,cutoff) for e in events]
        latest=events[-1];lc=latest['capture'];last=times[-1]
        for key,(value,basis) in maps[-1][0].items():
            lo=hi=None;before=after=None;reason='No observed numerical change'; i=len(events)-1
            # Walk backwards over the same value and same assumptions.
            while i>0 and maps[i-1][0].get(key)==(value,basis) and times[i]-times[i-1]<=MAX_GAP:i-=1
            if i>0:
                prev=maps[i-1][0].get(key)
                if prev is None:reason='Previous exact player/metric missing or ambiguous'
                elif times[i]-times[i-1]>MAX_GAP:reason='Observation gap exceeds 60 minutes'
                elif prev[1]!=basis:reason='Role basis or provider salary changed'
                elif prev[0]==value:reason='No numerical change'
                elif any(m[0].get(key)==(value,basis) for m in maps[:i-1]):reason='Repeated earlier value; possible cache rollback'
                else:
                    lo,hi=times[i-1],times[i];before,after=events[i-1]['capture'],events[i]['capture'];reason='Observed change; explicit review required'
            if len(set(times))!=len(times):reason='Conflicting capture times';lo=hi=None
            elif event_key(latest) not in active:reason='No current successful capture';lo=hi=None
            elif cutoff-last>MAX_LAST_SEEN_AGE:reason='Last observation older than 45 minutes';lo=hi=None
            elif lo is not None and cutoff-lo>MAX_AGE:reason='Change lower bound older than six hours';lo=hi=None
            eligible=bool(lo is not None and maps[-1][1] and maps[i][1] and maps[i-1][1] and basis[0]!='conditional_on_playing')
            output.append(dict(provider=provider,source=url,fanduel_id=key[0],metric=key[1],value=value,published_at=None,
                timing_basis='observed_change_window',lower_bound=lo.isoformat() if lo is not None else None,
                upper_bound=hi.isoformat() if hi is not None else None,last_seen=last.isoformat(),
                previous_value=maps[i-1][0][key][0] if lo is not None else None,
                before_sha256=before['sha256'] if lo is not None else None,after_sha256=after['sha256'] if lo is not None else None,
                current_sha256=lc['sha256'],raw_reparsed=bool(maps[-1][1]),review_eligible=eligible,status=reason))
    return output


def reviewed_window(row, windows):
    """Require explicit review bound to exact computed interval and current bytes."""
    w=row.get('snapshot_window');r=row.get('review') or {}
    if not isinstance(w,dict) or row.get('published_at') not in (None,''):return None
    candidates=[x for x in windows if x==w and x['review_eligible'] and x['provider']==row.get('provider') and x['source']==row.get('source') and x['fanduel_id']==row.get('fanduel_id') and x['metric']==row.get('metric') and x['value']==row.get('value')]
    if len(candidates)!=1 or r.get('snapshot_window')!=w or not all(str(r.get(k) or '').strip() for k in ('cache_and_update_evidence','permitted_access_evidence')):return None
    capture=row.get('numerical_capture') or {}
    if capture.get('sha256')!=w['current_sha256'] or stamp(capture.get('retrieved_at'))!=stamp(w['last_seen']):return None
    return w


def metric_time(row, metric, value_field, *, cutoff=None):
    """Use a verified observation lower bound without inventing publication."""
    if row.get('timing_basis')=='observed_change_window':
        from nba_registered_provider import CAPABILITIES, family_for_provider_url

        w=row.get('snapshot_window') or {};review=row.get('registered_review') or {}
        cap=CAPABILITIES.get(w.get('provider'))
        if (cap and metric in cap[2] and row.get('registered_review_family')==cap[1]
            and family_for_provider_url(row.get('source'))==cap[1] and pd.isna(row.get('published_at'))
            and (metric!='points' or row.get('fallback_basis_attested') is False)
            and review.get('snapshot_window')==w and w.get('raw_reparsed') is True
            and w.get('review_eligible') is True and w.get('metric')==metric and w.get('value')==row.get(value_field)
            and w.get('fanduel_id')==row.get('fanduel_id') and w.get('source')==row.get('source')):
            return w.get('lower_bound')
        return None
    capture = row.get('numerical_capture')
    if isinstance(capture, dict) and capture.get('published_at') not in (None, ''):
        from slate_research import NBA_HOUSE

        url = row.get('source')
        slate_date = capture.get('slate_date')
        expected_url = f'{NBA_HOUSE}/{slate_date}' if url == NBA_HOUSE else url
        published, seen, direct = publication_times(pd.Series([
            capture.get('published_at'), capture.get('retrieved_at'), row.get('published_at'),
        ]))
        if (not expected_url or capture.get('url') != expected_url
                or row.get('slate_date') not in (None, '', slate_date)
                or not re.fullmatch(r'[a-fA-F0-9]{64}', str(capture.get('sha256', '')))
                or pd.isna(published) or pd.isna(seen) or published > seen
                or cutoff is not None and seen > pd.Timestamp(cutoff)
                or row.get('published_at') not in (None, '') and direct != published):
            return None
        return published
    return row.get('published_at', row.get('observed_at'))


def point_time(row, *, cutoff=None):
    """Native ordinary-point freshness; fallback still requires publication."""
    return metric_time(row, 'points', 'points', cutoff=cutoff)


def apply_news_windows(windows,pool,notes,slate,cutoff):
    """Show the exact known player/team status boundary before operator review.

    A missing boundary is not proof of full official injury-report coverage.
    The native scorer separately enforces its own news gate on admitted rows.
    """
    if not windows:return windows
    from slate_research import match_public
    from prelock import REQUIRED, official_state_history, official_changes, review_prelock_evidence, team_opportunity_changes
    matched=match_public(pool,[r for r in notes if r.get('official') is True],slate=slate)
    frame=pd.DataFrame(matched).reindex(columns=sorted(REQUIRED|{'retrieved_at'}))
    reviewed=review_prelock_evidence(pool,frame,cutoff)
    history=official_state_history(reviewed,cutoff)
    changes=official_changes(history)
    teams=pool.set_index('fanduel_id').team
    transitions=team_opportunity_changes(pool,changes)
    by_player=changes.groupby('fanduel_id').observed_at.max();by_team=transitions.groupby(transitions.fanduel_id.map(teams)).observed_at.max()
    for w in windows:
        boundary=max((x for x in (by_player.get(w['fanduel_id'],pd.NaT),by_team.get(teams.get(w['fanduel_id']),pd.NaT)) if pd.notna(x)),default=pd.NaT)
        w['latest_known_official_change']=boundary.isoformat() if pd.notna(boundary) else None
        w['news_window_status']='No matched event; verify official coverage separately'
        if pd.notna(boundary):
            lo=stamp(w.get('lower_bound'))
            if pd.isna(lo) or lo<boundary:
                w['review_eligible']=False;w['news_window_status']='Change window does not establish post-news observation'
            else:w['news_window_status']='Observed change interval after known event; basis review still required'
    return windows


def verify_snapshot_effects(rows, scores, *, require_applied=True):
    """Trace observed-window inputs through native strict or reviewed scoring."""
    import json
    by_id=scores.set_index('fanduel_id');results=[]
    for r in rows:
        if r.get('snapshot_window') is None or r.get('metric') not in {'points','minutes'}:
            continue
        pid=r['fanduel_id'];w=r['snapshot_window'];scored=by_id.loc[pid] if pid in by_id.index else None
        refs=json.loads(scored['projection_sources_json']) if scored is not None and r['metric']=='points' else []
        matched = any(x.get('source')==r['source'] and x.get('timing_basis')=='observed_change_window'
                      and x.get('snapshot_window')==w and abs(float(x['points'])-float(r['value']))<1e-8 for x in refs)
        source_count = int(scored['projection_source_count']) if scored is not None else 0
        reached = matched and source_count >= 2
        effective = reached and scored['blend_status'] == '60/40 blend applied' if scored is not None and 'blend_status' in scored else reached
        if scored is not None and r['metric'] == 'minutes' and scored.get('minutes_method') == 'prelock_independent_consensus':
            workload = json.loads(scored.get('prelock_minutes_sources_json', '[]'))
            source_count = len(workload)
            reached = any(note['source'] == r['source'] and note['minutes'] == r['value']
                          and note['capture_sha256'] == w['current_sha256']
                          and stamp(note['observed_at']) == stamp(w['lower_bound']) for note in workload)
            effective = reached and source_count >= 2 and math.isclose(
                float(pd.Series([note['minutes'] for note in workload]).median()), scored['adjusted_minutes'])
        if scored is not None and scored.get('agreement_channel') == r['metric']:
            proof = json.loads(scored['agreement_evidence_json'])
            selected, _ = proof.get('lanes', {}).get(r['metric'], (None, ''))
            votes = selected['votes'] if selected else []
            applied = any(vote.get('source')==r['source'] and vote.get('observed_freshness')==w
                          and vote['value']==r['value'] and vote['role']=='estimate' for vote in votes)
            if applied:
                reached = effective = True
                source_count = len(votes)
        if require_applied and not reached:
            raise ValueError(f'Reviewed snapshot source did not reach native consensus: {pid} {r["provider"]}')
        points = scored['adjusted_fd_points'] if scored is not None else None
        results.append(dict(fanduel_id=pid, provider=r['provider'], value=r['value'], window=w,
            actual_source_count=source_count, reached_consensus=reached, applied_to_score=effective,
            actual_adjusted_fd_points=float(points) if pd.notna(points) else None))
    return results
