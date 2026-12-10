"""Exact reference intake across all existing boards, separate from forecast admission."""
from base64 import b64decode
from collections import Counter
from hashlib import sha256
import math
import pandas as pd
from evidence import publication_times
from slate_research import match_public, match_opponent_reference

# Explicit field semantics: partial component estimates are not complete FD scores.
METRICS = {
    'LineupExperts': {'reference_fd': 'points'},
    'FantasySportsEdge': {'reference_points': 'points'},
    'Fantasy Team Advisors': {'reference_points':'points','reference_minutes':'minutes',
                             'reference_ceiling':'p85','reference_ownership':'ownership'},
    'MatchWiz': {'reference_minutes':'minutes','reference_pts':'scoring_points',
                 'reference_reb':'rebounds','reference_ast':'assists'},
    'KeelStats': {'reference_minutes':'minutes'},
    'Edgehalla': {'reference_minutes':'minutes','reference_points':'points',
                  'reference_pts':'scoring_points','reference_rebounds':'rebounds',
                  'reference_assists':'assists','reference_steals':'steals',
                  'reference_blocks':'blocks','reference_turnovers':'turnovers'},
}


def _capture_ok(record, captures, slate, cutoff):
    meta=record.get('numerical_capture') or {}; h=meta.get('sha256'); raw=captures.get(h) if h else None
    if not raw: return False
    if any(meta.get(k)!=raw.get(k) for k in ('url','sha256','slate_date','retrieved_at')): return False
    if meta.get('url')!=record.get('source',meta.get('url')) or meta.get('slate_date')!=slate.isoformat(): return False
    seen=publication_times(pd.Series([meta.get('retrieved_at')])).iloc[0]
    if pd.isna(seen) or seen>cutoff or seen.tz_convert('America/New_York').date()!=slate: return False
    try:
        data=b64decode(raw['payload_b64'],validate=True)
        return bool(data and sha256(data).hexdigest()==h)
    except (KeyError,ValueError,TypeError): return False


def reference_review_queue(references, captures, pool, slate, cutoff):
    """Every exact matched board value remains visible, with its own evidence limitations.

    No reference row is promoted here. Unmatched and ambiguous rows remain in the
    source summary, and values without original bytes are explicitly marked.
    """
    cutoff=pd.Timestamp(cutoff)
    if cutoff.tzinfo is None: raise ValueError('Aware cutoff required')
    records=[];summary=[]; ids=pool.set_index('fanduel_id')
    for provider,fields in METRICS.items():
        board=references.get(provider,([],None))
        raw=board[0] or []
        exact=match_public(pool,raw,slate=slate)
        counts=Counter(r['fanduel_id'] for r in exact)
        unique=[r for r in exact if counts[r['fanduel_id']]==1]
        opponent=[]
        if provider=='FantasySportsEdge':
            opponent=match_opponent_reference(pool,[r for r in raw if 'reference_opponent' in r])
            # Opponent-only match is explicitly advisory, never an exact source identity.
        seen=set();valid_bytes=0;dated=0
        for row in unique:
            pid=row['fanduel_id']; capture_ok=_capture_ok(row,captures,slate,cutoff)
            pub=publication_times(pd.Series([row.get('published_at')])).iloc[0]
            timed=not pd.isna(pub) and cutoff-pd.Timedelta(hours=6)<=pub<=cutoff
            if timed and capture_ok:
                acquired=publication_times(pd.Series([row['numerical_capture']['retrieved_at']])).iloc[0]
                timed=pub<=acquired
            valid_bytes+=int(capture_ok);dated+=int(timed)
            salary=row.get('reference_salary')
            reasons=[]
            if not capture_ok:reasons.append('Original response bytes not verified')
            if not timed:reasons.append('Publication time unknown, future or stale')
            if salary is not None and float(salary)!=float(ids.loc[pid,'salary']):reasons.append('Provider salary mismatch')
            if provider=='FantasySportsEdge':reasons.append('Aggregate source lineage not independently established')
            if provider=='KeelStats':reasons.append('Returning player redistribution limitation; role review required')
            if provider=='Edgehalla' or row.get('conditional_on_playing') is True:reasons.append('Conditional on playing; not unconditional')
            if provider=='MatchWiz':reasons.append('Partial stat line and projected role only')
            if provider=='LineupExperts':reasons.append('Converted stat line; publication timing and basis need review')
            reasons.append('Explicit basis and independent lineage review required')
            for field,metric in fields.items():
                v=row.get(field)
                if isinstance(v,bool):continue
                try:v=float(v)
                except (ValueError,TypeError):continue
                if not math.isfinite(v):continue
                k=(provider,pid,metric)
                if k in seen:continue
                seen.add(k)
                records.append(dict(provider=provider,fanduel_id=pid,player=ids.loc[pid,'fanduel_name'],team=ids.loc[pid,'team'],game=ids.loc[pid,'game'],contest_salary=int(ids.loc[pid,'salary']),provider_salary=salary,metric=metric,value=v,source=row.get('source') or (row.get('numerical_capture') or {}).get('url'),published_at=row.get('published_at'),retrieved_at=(row.get('numerical_capture') or {}).get('retrieved_at'),capture_sha256=(row.get('numerical_capture') or {}).get('sha256'),raw_verified=capture_ok,publication_current=timed,projection_basis=row.get('projection_basis','unknown'),status='review_only',limitations='; '.join(reasons)))
        summary.append(dict(provider=provider,board_rows=len(raw),exact_unique_players=len(unique),ambiguous_matches=len(exact)-len(unique),opponent_only_advisory_rows=len(opponent),players_with_verified_raw_bytes=valid_bytes,players_with_current_publication=dated,scoring_admission=0))
    return records, summary
