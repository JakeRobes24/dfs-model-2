"""Typed, operator-reviewed current-slate provider capture. No invented timestamps or metrics.

A registered provider is not necessarily an independent or accessible forecast.
This is an isolated import route for actual authorized evidence, not an API client.
"""
from urllib.parse import urlsplit
from hashlib import sha256
import base64, math, re
import pandas as pd
from evidence import publication_times
from nba_numerical_agreement import PUBLISHED_FD_PROJECTION
from provider_identity import forecast_lineage_keys, provider_family

# Capability is deliberately per metric. Historical data and news do not vote as forecasts.
# Percentile claims require the exact P85 basis, not an arbitrary "ceiling" label.
CAPABILITIES = {
 'Fantasy Team Advisors': ('fantasyteamadvisors.com', 'fantasy-team-advisors', {'points','minutes','p85'}),
 'LineupExperts': ('lineupexperts.com', 'lineupexperts', {'points'}),
 'RotoGrinders': ('rotogrinders.com', 'rotogrinders', {'points','minutes','p85'}),
 'PropSims': ('propsims.com', 'propsims', {'points','minutes','p85'}),
 'Daily Fantasy Fuel': ('dailyfantasyfuel.com', 'daily-fantasy-fuel', {'points'}),
 'RotoWire': ('rotowire.com', 'rotowire', {'minutes'}),
 'NBA House': ('nbahouse.net', 'nba-house', {'minutes'}),
 'Edgehalla': ('edgehalla.com', 'edgehalla', {'points','minutes'}),
 'MatchWiz': ('matchwiz.ai', 'matchwiz', {'points','minutes'}),
 'KeelStats': ('keelstats.com', 'keelstats', {'minutes'}),
 'TheCapper': ('thecapper.io', 'thecapper', {'minutes'}),
 'Drop Coverage': ('thedropcoverage.com', 'drop-coverage', {'points','minutes'}),
 'DraftEdge': ('draftedge.com', 'draftedge', {'points'}),
 'RotoQL / stat-api': ('stat-api.com', 'rotoql-stat-api', {'points','minutes','p85'}),
 'SportsDataIO': ('sportsdata.io', 'sportsdataio', {'points','minutes'}),
 'Parlae': ('parlae.io', 'parlae', {'points','minutes'}),
 'Vektor Labs': ('vektorlabs.app', 'vektor-labs', {'minutes'}),
 'TipoffLab': ('tipofflab.com', 'tipofflab', {'minutes'}),
 'Courtside': ('courtside.higgsfield.app', 'courtside', {'minutes'}),
 'StatRankings': ('statrankings.com', 'statrankings', {'points','minutes'}),
 # SpreadModel is conditional on playing by default. Only explicitly verified
 # unconditional expected values may be imported; conditional P85 is NOT eligible.
 'SpreadModel': ('spreadmodel.com', 'spreadmodel', {'points','minutes'}),
}
# No generic automatic import for undisclosed aggregates or source identity ambiguity.


def _host(url):
    try:
        u=urlsplit(url)
        if u.scheme == 'https' and not u.username and not u.password and u.port in (None, 443):
            return (u.hostname or '').removeprefix('www.')
    except (ValueError,TypeError): return ''
    return ''


def family_for_provider_url(url):
    host=_host(url)
    for domain,family,_ in CAPABILITIES.values():
        if host==domain or host.endswith('.'+domain): return family
    known = provider_family(host)
    return known if known and any(known == family for _, family, _ in CAPABILITIES.values()) else None


def _number(value, lo, hi):
    if isinstance(value,bool): return None
    try: value=float(value)
    except (TypeError,ValueError): return None
    return value if math.isfinite(value) and lo<=value<=hi else None


def _stamp(value):
    return publication_times(pd.Series([value])).iloc[0]


def normalize_reviewed_rows(rows, pool, slate, cutoff, *, snapshot_windows=(),
                            agreement_clockless=None, agreement_schedule=(), admission_candidate=False,
                            admission_freshness=None):
    """Convert actual reviewed rows to exact native evidence and audit every rejection.

    The reviewer must establish role basis, independent lineage and source timing;
    the code checks binding, source identity, range, bytes, and contest identity.
    A same-day retrieval alone never stands in for a source publication.
    """
    from slate_research import PROPSIMS, _parse_propsims_board, match_public
    cutoff=pd.Timestamp(cutoff)
    if cutoff.tzinfo is None: raise ValueError('Aware cutoff required')
    notes, points, ceilings, audit=[],[],[],[]
    ids=pool.set_index('fanduel_id')
    seen_keys=set()
    propsims_boards = {}
    minutes_boards = {}
    for r in rows:
        provider=r.get('provider'); metric=r.get('metric'); value=r.get('value'); pid=r.get('fanduel_id')
        reason=''; cap=CAPABILITIES.get(provider); source=r.get('source'); capture=r.get('numerical_capture') or {}; review=r.get('review') or {}
        from nba_snapshot_windows import reviewed_window
        window=reviewed_window(r,snapshot_windows) if r.get('snapshot_window') is not None else None
        agreement = agreement_clockless is not None
        observed = agreement_clockless.get((provider, metric, pid, source, str(capture.get('sha256')),
                                             str(capture.get('retrieved_at')))) if agreement else None
        if observed is not None and observed['value'] != value:
            observed = None
        if agreement:
            window = observed if r.get('snapshot_window') is None or window == observed else None
        pub=_stamp(window['lower_bound'] if window else r.get('published_at')); seen=_stamp(capture.get('retrieved_at')); checked=_stamp(review.get('reviewed_at'))
        freshness = (admission_freshness or {}).get(pid)
        recheck = freshness.get(metric) if isinstance(freshness, dict) else None
        older_original = (isinstance(recheck, dict) and recheck.get('forecast_id') == capture.get('sha256')
                          and window is None and metric in {'points', 'minutes'} and pd.notna(pub)
                          and pub.tz_convert('America/New_York').date() == slate)
        n=_number(value,0,48 if metric=='minutes' else 150)
        published_projection = r.get('forecast_statistic') == PUBLISHED_FD_PROJECTION
        action = review.get('agreement_decision')
        raw_role_review = action == 'recover_missing_daily_role_review' or (
            admission_candidate and action == 'bounded_role_review')
        comparable_review = (action in {'supersede_daily', 'recover_missing_daily', 'recover_missing_daily_role_review', 'bounded_role_review'} or
                             action in {'review_disagreement', 'review_deeper_disagreement'}
                             and bool(str(review.get('daily_conflict_evidence') or '').strip()))
        expected_statistic = {'points': 'expected_fd_points', 'minutes': 'expected_minutes', 'p85': 'fd_p85'}.get(metric)
        if provider == 'PropSims' and source == PROPSIMS and metric == 'minutes':
            expected_statistic = 'overall_median'
        key=(provider,metric,pid,str(pub))
        if not cap or metric not in cap[2] or family_for_provider_url(source)!=cap[1]: reason='Provider/metric not verified for this pathway'
        elif r.get('platform')!='FanDuel' or r.get('slate_date')!=slate.isoformat() or not isinstance(pid,str) or pid not in ids.index: reason='Wrong platform/date/identity'
        elif not match_public(pool,[r],slate=slate) or _number(r.get('salary'),0,60000)!=float(ids.loc[pid,'salary']): reason='Contest player/team/game/salary mismatch'
        elif n is None: reason='Invalid numerical value'
        elif published_projection and (metric != 'points' or provider in {'PropSims', 'Edgehalla'}
                or r.get('projection_basis') != 'undocumented' or r.get('conditional_on_playing') is not None
                or not comparable_review
                or not all(str(review.get(k) or '').strip() for k in ('comparability_evidence', 'workload_evidence'))):
            reason='Published points require a documented comparable, non-conditional board and workload review'
        elif not published_projection and (r.get('projection_basis')!='unconditional' or r.get('conditional_on_playing') is not False): reason='Invalid value or conditional/unknown role basis'
        elif not published_projection and r.get('forecast_statistic') != expected_statistic: reason='Wrong metric semantics'
        elif (r.get('snapshot_window') is not None or provider == 'MatchWiz') and window is None:
            reason='Unverified observation window'
        elif (any(pd.isna(x) for x in (pub,seen,checked)) or not pub<=seen<=checked<=cutoff
              or pub < cutoff-pd.Timedelta(hours=6) and not older_original
              or seen.tz_convert('America/New_York').date()!=slate): reason='Unverified/stale/future timing'
        elif capture.get('url')!=source or capture.get('slate_date')!=slate.isoformat() or not re.fullmatch(r'[a-f0-9]{64}',str(capture.get('sha256',''))): reason='Invalid capture metadata'
        elif review.get('decision')!='verified_current_slate_metric' or review.get('provider')!=provider or review.get('fanduel_id')!=pid or review.get('metric')!=metric or review.get('value')!=value or review.get('capture_sha256')!=capture.get('sha256') or review.get('independent_family')!=cap[1] or not all(str(review.get(k) or '').strip() for k in ('basis_evidence','lineage_evidence','reason')): reason='Unbound or incomplete operator review'
        elif ('feed', 'daily') in forecast_lineage_keys(r, cap[1]): reason='Provider uses the original DAILY feed'
        else:
            try:
                encoded=capture.get('payload_b64','')
                if not isinstance(encoded,str) or len(encoded)>8*1024*1024: raise ValueError()
                raw=base64.b64decode(encoded,validate=True)
                if not raw or sha256(raw).hexdigest()!=capture['sha256']: raise ValueError()
            except (ValueError,TypeError): reason='Capture bytes absent or digest mismatch'
            if not reason and action == 'native_minutes_median':
                # The workload value must come from the dated original table or
                # the existing exact, reparsed observation interval.
                from slate_research import FTA_NBA_PREVIEW, ROTOGRINDERS, parse_rotogrinders_capture

                try:
                    if metric != 'minutes' or expected_statistic != 'expected_minutes':
                        raise ValueError('Only expected minutes can enter this review')
                    if window is not None:
                        if window.get('raw_reparsed') is not True:
                            raise ValueError('Workload update lacks original parsing')
                    elif provider != 'Fantasy Team Advisors' or source != FTA_NBA_PREVIEW:
                        token = (capture['sha256'], capture['retrieved_at'], source)
                        if token not in minutes_boards:
                            if source == ROTOGRINDERS:
                                (rows, _), _ = parse_rotogrinders_capture(
                                    raw, slate, cutoff, capture, schedule=agreement_schedule,
                                    allow_same_slate_history=older_original)
                                by_id = {}
                                for item in match_public(pool, rows, slate=slate):
                                    by_id.setdefault(item['fanduel_id'], []).append(item)
                                minutes_boards[token] = {
                                    key: (values[0]['minutes'], _stamp(values[0].get('published_at')
                                          or values[0].get('observed_at')))
                                    for key, values in by_id.items() if len(values) == 1}
                            else:
                                # Dated lineup pages can identify scope but their
                                # retrieval clock alone never supplies publication.
                                raise ValueError('Use the supported observed workload window')
                        if minutes_boards[token].get(pid) != (n, pub):
                            raise ValueError('Player workload or publication differs from the original')
                    # The dated FTA preview is independently reparsed below.
                except (ValueError, TypeError, KeyError, IndexError):
                    reason = 'Native workload review needs an exact reparsed original value and verified clock'
            if not reason and raw_role_review:
                # Only original boards with a native exact reparser may enter this
                # new gap-only path. Do not trust a typed value merely because a hash exists.
                from slate_research import DFF, ROTOGRINDERS, parse_dff_capture, parse_rotogrinders_capture
                try:
                    if not agreement or metric not in {'points', 'minutes'}:
                        raise ValueError('Gap review requires an original dated board')
                    if not str(review.get('workload_evidence') or '').strip():
                        raise ValueError('Missing workload review')
                    if window is not None:
                        # The existing native observed-change window already reparsed both original
                        # captures and requires exact current bytes, value and bounded clocks.
                        if (metric != 'minutes' or provider not in {'NBA House', 'RotoWire', 'MatchWiz'}
                                or window.get('raw_reparsed') is not True or window.get('review_eligible') is not True
                                or window.get('current_sha256') != capture['sha256'] or window.get('value') != n):
                            raise ValueError('Unverified original workload change window')
                        parsed = None
                    elif provider == 'Daily Fantasy Fuel' and source == DFF and metric == 'points':
                        parsed, _ = parse_dff_capture(raw, slate, cutoff, capture,
                                                      allow_same_slate_history=older_original)
                    elif provider == 'RotoGrinders' and source == ROTOGRINDERS:
                        (minutes_rows, points_rows), _ = parse_rotogrinders_capture(raw, slate, cutoff, capture,
                            schedule=agreement_schedule, allow_same_slate_history=older_original)
                        parsed = points_rows if metric == 'points' else minutes_rows
                    else:
                        raise ValueError('Original dated reparser not supported for this gap review')
                    if parsed is not None:
                        matches = [item for item in match_public(pool, parsed, slate=slate) if item['fanduel_id'] == pid]
                        if (len(matches) != 1 or matches[0].get(metric) != n
                                or _stamp(matches[0].get('published_at') or matches[0].get('observed_at')) != pub):
                            raise ValueError('Original player value or publication does not match')
                    # Both public point boards have undocumented mean/DNP semantics.
                    if metric == 'points' and not published_projection:
                        raise ValueError('Public points must retain published-projection semantics')
                except (ValueError, TypeError, KeyError, IndexError):
                    reason = 'Single-source gap review original board does not reproduce the exact dated compatible metric'
            if not reason and provider=='Fantasy Team Advisors':
                from slate_research import FTA_NBA_PREVIEW, parse_fta_nba_capture, match_public
                if source==FTA_NBA_PREVIEW:
                    try:
                        board, stamp, _, _=parse_fta_nba_capture(raw,slate,cutoff,sorted(set(pool.game)),capture)
                        field={'points':'reference_points','minutes':'reference_minutes','p85':'reference_ceiling'}[metric]
                        matches=[x for x in match_public(pool,board,slate=slate) if x['fanduel_id']==pid]
                        if len(matches)!=1 or matches[0].get(field)!=n or matches[0].get('reference_salary')!=float(ids.loc[pid,'salary']) or pd.Timestamp(stamp)!=pub:
                            raise ValueError('Value mismatch')
                    except (ValueError,TypeError,KeyError,IndexError):reason='FTA raw capture does not reproduce the reviewed value'
            if not reason and provider == 'PropSims' and source == PROPSIMS:
                try:
                    token = capture['sha256']
                    if token not in propsims_boards:
                        (workload, distributions), _ = _parse_propsims_board(
                            raw, slate, cutoff, allow_same_slate_history=older_original)
                        propsims_boards[token] = {
                            'minutes': match_public(pool, workload, slate=slate),
                            'p85': match_public(pool, distributions, slate=slate),
                        }
                    values = propsims_boards[token].get(metric, ())
                    matches = [row for row in values if row['fanduel_id'] == pid]
                    field = 'minutes' if metric == 'minutes' else 'fd_p85'
                    if (len(matches) != 1 or matches[0].get(field) != n
                            or _stamp(matches[0].get('published_at') or matches[0]['observed_at']) != pub):
                        raise ValueError('Original PropSims basis, value or clock mismatch')
                except (ValueError, TypeError, KeyError, IndexError):
                    reason = 'PropSims original board does not reproduce the reviewed metric'
            if not reason and older_original and pub < cutoff-pd.Timedelta(hours=6) and not (
                    raw_role_review or provider == 'PropSims' or action == 'native_minutes_median'):
                reason = 'Older forecast needs an exact original metric reparse for event-aware review'
        if key in seen_keys: reason='Duplicate provider/metric/player publication'
        seen_keys.add(key)
        audit.append(dict(provider=provider,metric=metric,fanduel_id=pid,value=value,status=reason or 'Validated operator capture',family=cap[1] if cap else None))
        if reason: continue
        clean_capture={k:v for k,v in capture.items() if k!='payload_b64'}
        common=dict(fanduel_id=pid,player=r['player'],team=r['team'],game=r['game'],source=source,slate_date=slate.isoformat(),published_at=pub.isoformat(),observed_at=pub.isoformat(),retrieved_at=seen.isoformat(),projection_basis='unconditional',conditional_on_playing=False,registered_review_family=cap[1],numerical_capture=clean_capture,registered_review=review)
        if raw_role_review:
            common['gap_review_reparsed'] = True
        if window:
            common.update(published_at=None, observed_at=window['lower_bound'], timing_basis='observed_change_window',
                          snapshot_window=window, observed_freshness=window)
        if agreement and observed is not None:
            common['observed_freshness'] = observed
        if agreement:
            common.update({key: r[key] for key in ('status', 'evidence_status', 'play_probability', 'reliable') if key in r})
        if published_projection:
            points.append({**common, 'points': n, 'forecast_statistic': PUBLISHED_FD_PROJECTION,
                           'projection_basis': 'undocumented', 'conditional_on_playing': None,
                           'fallback_basis_attested': False})
        elif metric=='points':
            points.append(dict(common,points=n,forecast_statistic='expected_fd_points',fallback_basis_attested=False,operator_consensus_review=dict(decision='reviewed_ordinary_fd_points',slate_date=slate.isoformat(),fanduel_id=pid,source=source,capture_sha256=capture['sha256'],points=n,reason=review['reason'])))
        elif metric=='minutes':
            notes.append(dict(common,minutes=n,official=False,status=common.get('status', ''),starter='',role='',independent_group=cap[1],
                              forecast_statistic=expected_statistic))
        else:
            ceilings.append(dict(common,fd_p85=n,forecast_statistic='fd_p85',ceiling_percentile=85,registered_p85=True))
    # Contradictory duplicate observations cannot silently revive earlier rows.
    duplicates={ (a['provider'],a['metric'],a['fanduel_id']) for a in audit if a['status'].startswith('Duplicate') }
    if duplicates:
        def keep(rs,metric):return [r for r in rs if (r['registered_review']['provider'],metric,r['fanduel_id']) not in duplicates]
        notes,points,ceilings=keep(notes,'minutes'),keep(points,'points'),keep(ceilings,'p85')
    return notes,points,ceilings,pd.DataFrame(audit,columns=['provider','metric','fanduel_id','value','status','family'])


def fta_pending_review(references, captures, pool, slate, cutoff):
    """Build source-bound review candidates from an actual FTA capture; never auto-attest basis."""
    from slate_research import match_public, FTA_NBA_PREVIEW
    records=references.get('Fantasy Team Advisors', ([],None))[0]
    ids=pool.set_index('fanduel_id'); result=[]
    for r in match_public(pool,records,slate=slate):
        capture=r.get('numerical_capture') or {}; raw=captures.get(capture.get('sha256'))
        if not raw or raw.get('url')!=FTA_NBA_PREVIEW or r.get('platform')!='FanDuel' or r.get('ceiling_percentile')!=85:
            continue
        pid=r['fanduel_id']; salary=ids.loc[pid,'salary']
        if r.get('reference_salary')!=salary:continue
        for metric,field,semantic,upper in [('points','reference_points','expected_fd_points',150),('minutes','reference_minutes','expected_minutes',48),('p85','reference_ceiling','fd_p85',150)]:
            val=_number(r.get(field),0,upper)
            if val is None:continue
            result.append(dict(provider='Fantasy Team Advisors',metric=metric,value=val,platform='FanDuel',fanduel_id=pid,player=r['player'],team=r['team'],game=r['game'],salary=int(salary),source=FTA_NBA_PREVIEW,slate_date=slate.isoformat(),forecast_statistic=semantic,published_at=r['published_at'],capture_sha256=capture['sha256'],projection_basis='unknown',conditional_on_playing=None,review_status='Requires explicit role basis, lineage and pre-lock timestamp review; not scoring evidence'))
    return result
