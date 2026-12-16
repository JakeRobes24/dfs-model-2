"""Exact reference intake across all existing boards, separate from forecast admission."""
from base64 import b64decode
from collections import Counter
from hashlib import sha256
import math
import json
import pandas as pd
from evidence import numerical_forecast_definition, publication_times
from nba_numerical_agreement import PUBLISHED_FD_PROJECTION
from slate_research import PROPSIMS, match_public, match_opponent_reference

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
                  'reference_blocks':'blocks','reference_turnovers':'turnovers',
                  'reference_three_pointers_made':'three_pointers_made'},
    'Drop Coverage': {'reference_minutes':'minutes','reference_pts':'scoring_points',
                      'reference_rebounds':'rebounds','reference_assists':'assists',
                      'reference_steals':'steals','reference_blocks':'blocks',
                      'reference_turnovers':'turnovers','reference_three_pointers_made':'three_pointers_made'},
}


def _capture_ok(record, captures, slate, cutoff, verified):
    meta=record.get('numerical_capture') or {}; h=meta.get('sha256'); raw=captures.get(h) if h else None
    if not raw: return False
    if any(meta.get(k)!=raw.get(k) for k in ('url','sha256','slate_date','retrieved_at')): return False
    source = record.get('source', meta.get('url'))
    from slate_research import NBA_HOUSE

    expected = f'{NBA_HOUSE}/{slate.isoformat()}' if source == NBA_HOUSE else source
    if meta.get('url')!=expected or meta.get('slate_date')!=slate.isoformat(): return False
    seen=publication_times(pd.Series([meta.get('retrieved_at')])).iloc[0]
    if pd.isna(seen) or seen>cutoff or seen.tz_convert('America/New_York').date()!=slate: return False
    if h not in verified:
        try:
            data = b64decode(raw['payload_b64'], validate=True)
            verified[h] = bool(data and sha256(data).hexdigest() == h)
        except (KeyError, ValueError, TypeError):
            verified[h] = False
    return verified[h]


def reference_review_queue(references, captures, pool, slate, cutoff, *, verified=None):
    """Every exact matched board value remains visible, with its own evidence limitations.

    No reference row is promoted here. Unmatched and ambiguous rows remain in the
    source summary, and values without original bytes are explicitly marked.
    """
    cutoff=pd.Timestamp(cutoff)
    if cutoff.tzinfo is None: raise ValueError('Aware cutoff required')
    verified = {} if verified is None else verified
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
            pid=row['fanduel_id']; capture_ok=_capture_ok(row,captures,slate,cutoff,verified)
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
            if provider=='Drop Coverage':reasons.append('Public market components; forecast basis and publication not verified')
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


def numerical_review_queue(references, points, captures, windows, pool, slate, cutoff, *, workload=()):
    """Prepare exact typed choices from verified captures and observed windows."""
    from nba_registered_provider import CAPABILITIES, family_for_provider_url

    verified = {}
    records, _ = reference_review_queue(references, captures, pool, slate, cutoff, verified=verified)
    caps = {family: (provider, metrics) for provider, (_, family, metrics) in CAPABILITIES.items()}
    prices = pool.set_index('fanduel_id').salary
    for row in match_public(pool, [*points, *workload], slate=slate):
        family = family_for_provider_url(row.get('source'))
        if family not in caps or not _capture_ok(row, captures, slate, pd.Timestamp(cutoff), verified):
            continue
        provider, metrics = caps[family]
        meta = row['numerical_capture']
        from nba_snapshot_windows import stamp

        reported = row.get('published_at')
        captured = meta.get('published_at')
        if reported not in (None, '') and captured not in (None, '') and stamp(reported) != stamp(captured):
            continue
        reported = captured if reported in (None, '') else reported
        published, retrieved = stamp(reported), stamp(meta['retrieved_at'])
        dated = pd.notna(published) and pd.Timestamp(cutoff) - pd.Timedelta(hours=6) <= published <= retrieved
        if reported not in (None, '') and not dated:
            continue
        for metric, field in (('points', 'points'), ('p85', 'fd_p85'), ('minutes', 'minutes')):
            definition = numerical_forecast_definition(metric, row.get('forecast_statistic'),
                                                      row.get('projection_basis'), row.get('conditional_on_playing'))
            if (metric not in metrics or row.get(field) is None or definition['conditional_on_playing']
                    or metric == 'points' and definition['kind'] in {'median','ceiling'}):
                continue
            records.append(dict(provider=provider, metric=metric, value=row[field], fanduel_id=row['fanduel_id'],
                player=row['player'], team=row['team'], game=row['game'], source=meta['url'],
                contest_salary=int(prices[row['fanduel_id']]), provider_salary=None, raw_verified=True,
                publication_current=dated, published_at=reported, capture_sha256=meta['sha256'],
                retrieved_at=meta['retrieved_at'], projection_basis=row.get('projection_basis'),
                limitations='Verify projection basis, permitted use, independent lineage and current role'))
    eligible = {}
    for row in records:
        cap = CAPABILITIES.get(row['provider'])
        if (not cap or row['metric'] not in cap[2] or not row['raw_verified']
                or row['projection_basis'] == 'conditional_on_playing'
                or row['provider_salary'] not in (None, row['contest_salary'])):
            continue
        matching = [w for w in windows if w['review_eligible'] and
                    (w['provider'], w['fanduel_id'], w['metric'], w['current_sha256'], w['value']) ==
                    (row['provider'], row['fanduel_id'], row['metric'], row['capture_sha256'], row['value'])]
        if not row['publication_current'] and len(matching) != 1:
            # Keep it in the reference ledger; there is no decision to apply yet.
            continue
        snapshot = None if row['publication_current'] else matching[0]
        bound = {key: row[key] for key in ('provider', 'metric', 'value', 'fanduel_id', 'player', 'team', 'game',
                                          'source', 'published_at', 'retrieved_at', 'capture_sha256', 'limitations')}
        bound.update(salary=row['contest_salary'], snapshot_window=snapshot)
        token = sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest()
        eligible[token] = bound
    return eligible


def reviewed_numerical_choices(decisions, choices, captures, slate, cutoff):
    """Convert concise explicit reviewer decisions into the existing typed gate."""
    result, seen = [], set()
    for decision in decisions:
        token = decision.get('review_id')
        if decision.get('decision') in ('', 'hold'):
            continue
        if (token in seen or token not in choices or decision.get('decision') != 'approve'
                or any(not str(decision.get(key) or '').strip() for key in
                       ('basis_evidence','lineage_evidence','access_evidence','role_evidence','reason'))):
            raise ValueError('Each approved NBA source review must match one captured row and documented evidence.')
        row = choices[token]
        from nba_registered_provider import CAPABILITIES

        _, family, _ = CAPABILITIES[row['provider']]
        review = dict(decision='verified_current_slate_metric', independent_family=family,
                      reviewed_at=pd.Timestamp(cutoff).isoformat(), provider=row['provider'], fanduel_id=row['fanduel_id'],
                      metric=row['metric'], value=row['value'], capture_sha256=row['capture_sha256'],
                      basis_evidence=decision['basis_evidence'], lineage_evidence=decision['lineage_evidence'],
                      permitted_access_evidence=decision['access_evidence'], role_and_availability_evidence=decision['role_evidence'],
                      reason=decision['reason'])
        action = (decision.get('agreement_decision') or '').strip()
        lineages = [text.strip() for text in (decision.get('projection_lineages') or '').split('|') if text.strip()]
        daily_conflict = (decision.get('daily_conflict_evidence') or '').strip()
        spread_action = (decision.get('source_disagreement_decision') or '').strip()
        if lineages:
            review['projection_lineages'] = lineages
        if (decision.get('reviewer') or '').strip():
            review['reviewer'] = decision['reviewer']
        if daily_conflict:
            review['daily_conflict_evidence'] = daily_conflict
        if spread_action:
            if (spread_action not in {'review_disagreement', 'review_deeper_disagreement'}
                    or not (decision.get('disagreement_evidence') or '').strip()):
                raise ValueError('Source spread resolution requires its review band and supporting evidence.')
            review['source_disagreement_decision'] = spread_action
        if action:
            actions = {'review_disagreement', 'review_deeper_disagreement', 'supersede_daily', 'recover_missing_daily', 'recover_missing_daily_role_review', 'bounded_role_review'}
            action_allowed = action in actions or (action == 'native_minutes_median' and row['metric'] == 'minutes')
            if (row['metric'] not in {'minutes', 'points'} or not action_allowed or not lineages
                    or not (decision.get('reviewer') or '').strip()
                    or action not in {'recover_missing_daily','recover_missing_daily_role_review','bounded_role_review'} and not (decision.get('disagreement_evidence') or '').strip()
                    or action == 'recover_missing_daily' and row['metric'] != 'points'):
                raise ValueError('NBA consensus escalation requires an explicit reviewer, independent lineage and documented disagreement.')
            review.update(agreement_decision=action, reviewer=decision['reviewer'],
                          disagreement_evidence=(decision.get('disagreement_evidence') or '').strip())
        if action == 'recover_missing_daily_role_review':
            if not (decision.get('workload_evidence') or '').strip():
                raise ValueError('Single-source missing-DAILY review needs documented independent workload and role evidence.')
            review['workload_evidence'] = decision['workload_evidence']
        if action == 'bounded_role_review':
            if not daily_conflict or not (decision.get('workload_evidence') or '').strip():
                raise ValueError('Bounded role review needs separate workload and DAILY conflict review.')
            review['workload_evidence']=decision['workload_evidence']
        if row['snapshot_window'] is not None:
            if not str(decision.get('cache_and_update_evidence') or '').strip():
                raise ValueError('An undated NBA forecast requires a documented observed update interval.')
            review.update(snapshot_window=row['snapshot_window'], cache_and_update_evidence=decision['cache_and_update_evidence'])
        statistic = {'points':'expected_fd_points','minutes':'expected_minutes','p85':'fd_p85'}[row['metric']]
        if row['metric'] == 'minutes' and row['provider'] == 'PropSims' and row['source'] == PROPSIMS:
            statistic = 'overall_median'
        basis, conditional = 'unconditional', False
        if decision.get('forecast_definition') == 'published_projection':
            eligible_action = (action in {'supersede_daily', 'recover_missing_daily', 'recover_missing_daily_role_review', 'bounded_role_review'} or daily_conflict
                               and action in {'review_disagreement', 'review_deeper_disagreement'})
            if (row['metric'] != 'points' or not eligible_action or any(not (decision.get(k) or '').strip()
                    for k in ('comparability_evidence', 'workload_evidence'))):
                raise ValueError('Published NBA projections require documented comparability, workload and an explicit consensus review.')
            basis, conditional, statistic = 'undocumented', None, PUBLISHED_FD_PROJECTION
            review.update(comparability_evidence=decision['comparability_evidence'], workload_evidence=decision['workload_evidence'])
        result.append(dict(row, platform='FanDuel', slate_date=slate.isoformat(), projection_basis=basis,
                           conditional_on_playing=conditional, numerical_capture=captures[row['capture_sha256']],
                           review=review, forecast_statistic=statistic))
        seen.add(token)
    return result
