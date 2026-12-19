"""Candidate-only exact-date workload observations with an unknown update time.
No invented publication, no independent consensus vote, no missing-baseline recovery.
"""
import math
import pandas as pd
from nba_snapshot_windows import verified_bytes, stamp, _parsed, MAX_LAST_SEEN_AGE
from slate_research import match_public
from provider_identity import forecast_lineage_keys
from nba_registered_provider import CAPABILITIES, family_for_provider_url


def corroborating_workload(row, pool, slate, cutoff, cache):
    """Reparse a distinct current dated workload witness, never a numerical vote.

    This candidate supports the existing PropSims overall minute median only.
    Its published clock and play probability come from original bytes. The
    retrieval-only board keeps its own unknown update time. Unknown shared
    methodology is not a claim of independent forecasts.
    """
    witness = row.get('corroborating_capture')
    if witness is None:
        return None
    from slate_research import PROPSIMS
    if (not isinstance(witness, dict) or witness.get('url') != PROPSIMS
            or not str(row['review'].get('post_news_workload_evidence') or '').strip()
            or forecast_lineage_keys(row, CAPABILITIES[row['provider']][1]) &
               forecast_lineage_keys(dict(source=PROPSIMS, numerical_capture=witness), 'propsims')):
        raise ValueError('Workload witness must be distinct and explicitly reviewed')
    raw = verified_bytes(witness, slate, cutoff)
    seen = stamp(witness.get('retrieved_at'))
    checked = stamp(row['review'].get('reviewed_at'))
    if not raw or pd.isna(seen) or not cutoff - MAX_LAST_SEEN_AGE <= seen <= checked <= cutoff:
        raise ValueError('Workload witness bytes, date or retrieval time invalid')
    return _checked_propsims_workload(row, witness, seen, cutoff,
                                      _propsims_workload_index(raw, witness, pool, slate, cutoff, cache))


def _propsims_workload_index(raw, capture, pool, slate, cutoff, cache):
    from collections import defaultdict
    from slate_research import _parse_propsims_board

    key = ('post_news_propsims', capture['sha256'], capture['retrieved_at'])
    if key not in cache:
        (minutes, distributions), _ = _parse_propsims_board(raw, slate, cutoff)
        groups = []
        for records in (minutes, distributions):
            by_player = defaultdict(list)
            for entry in match_public(pool, records, slate=slate):
                by_player[entry['fanduel_id']].append(entry)
            groups.append(by_player)
        cache[key] = groups
    return cache[key]


def _checked_propsims_workload(row, capture, seen, cutoff, index):
    notes, distributions = index
    pid = row['fanduel_id']
    workloads = notes.get(pid, ())
    points = distributions.get(pid, ())
    if len(workloads) != 1 or len(points) != 1:
        raise ValueError('Workload witness lacks unique exact player match')
    minutes, distribution = workloads[0], points[0]
    published = stamp(minutes.get('observed_at'))
    probability = distribution.get('play_probability')
    value = minutes['minutes']
    if (pd.isna(published) or published != stamp(distribution.get('published_at'))
            or not cutoff - pd.Timedelta(hours=6) <= published <= seen
            or capture.get('published_at') not in (None, '', minutes['observed_at'])):
        raise ValueError('Workload witness publication time invalid')
    if probability is None or not .95 <= probability <= 1:
        raise ValueError('Workload witness participation below 95% or undocumented')
    if not 0 < value <= 48 or abs(value - row['value']) > 2:
        raise ValueError('Workload witness differs by more than two minutes or is out of range')
    return dict(source=capture['url'], family='propsims', value=float(value),
                published_at=published.isoformat(), retrieved_at=seen.isoformat(),
                capture_sha256=capture['sha256'], play_probability=probability,
                statistic='overall_minutes_median', role='corroboration_only',
                raw_reparsed=True)


def _prepare_workload_witnesses(records, captures, pool, slate, cutoff):
    from slate_research import PROPSIMS

    cache, boards = {}, []
    for capture in captures.values():
        if capture.get('url') != PROPSIMS:
            continue
        seen = stamp(capture.get('retrieved_at'))
        if pd.isna(seen) or not cutoff - MAX_LAST_SEEN_AGE <= seen <= cutoff:
            continue
        raw = verified_bytes(capture, slate, cutoff)
        if not raw:
            continue
        try:
            index = _propsims_workload_index(raw, capture, pool, slate, cutoff, cache)
        except (KeyError, TypeError, ValueError):
            continue
        boards.append((capture, seen, index))
    for row in records:
        if row['disposition'] != 'review_actual_player_or_team_event_and_current_workload':
            continue
        news = stamp(row['latest_known_news'])
        candidates, holds = [], set()
        for capture, seen, index in boards:
            if capture['sha256'] == row['capture_sha256']:
                holds.add('Workload witness shares original capture')
                continue
            try:
                item = _checked_propsims_workload(row, capture, seen, cutoff, index)
            except ValueError as exc:
                holds.add(str(exc))
                continue
            if stamp(item['published_at']) < news or stamp(row['retrieved_at']) < news:
                holds.add('Workload evidence predates the player or team event')
                continue
            candidates.append(item)
        row['workload_witness_candidates'] = candidates
        row['workload_witness_holds'] = sorted(holds) if boards else ['No verified current PropSims capture']


def retrieval_workload(row, pool, slate, cutoff, *, parsed_cache=None):
    capture = row.get('numerical_capture') or {}
    review = row.get('review') or {}
    provider = row.get('provider')
    cap = CAPABILITIES.get(provider)
    if (provider not in {'MatchWiz','NBA House','RotoWire'} or cap is None
            or row.get('metric') != 'minutes' or row.get('platform') != 'FanDuel'
            or row.get('slate_date') != slate.isoformat()
            or row.get('published_at') not in (None, '')
            or capture.get('published_at') not in (None, '')
            or row.get('projection_basis') != 'undocumented'
            or row.get('forecast_statistic') != 'published_minutes_projection'
            or row.get('conditional_on_playing') is not None
            or row.get('source') != capture.get('url')
            or family_for_provider_url(row.get('source')) != cap[1]):
        raise ValueError('Retrieval-only workload scope or semantics mismatch')
    retrieved = stamp(capture.get('retrieved_at'))
    checked = stamp(review.get('reviewed_at'))
    if (not verified_bytes(capture, slate, cutoff) or pd.isna(checked)
            or not cutoff - MAX_LAST_SEEN_AGE <= retrieved <= checked <= cutoff):
        raise ValueError('Retrieval-only capture bytes, date or review time invalid')
    matches = match_public(pool, [row], slate=slate)
    if len(matches) != 1 or matches[0]['fanduel_id'] != row.get('fanduel_id'):
        raise ValueError('Retrieval-only exact identity mismatch')
    player = pool.set_index('fanduel_id').loc[row['fanduel_id']]
    value = row.get('value')
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or not 0 < value <= 48
            or row.get('salary') != int(player.salary)):
        raise ValueError('Retrieval-only workload or contest salary invalid')
    keys = ('reviewer','reason','basis_evidence','lineage_evidence','permitted_access_evidence',
            'role_and_availability_evidence','cache_and_update_evidence','workload_evidence',
            'daily_conflict_evidence')
    if (review.get('decision') != 'verified_current_slate_metric'
            or review.get('agreement_decision') != 'retrieval_role_review'
            or review.get('provider') != provider or review.get('metric') != 'minutes'
            or review.get('fanduel_id') != row['fanduel_id'] or review.get('value') != value
            or review.get('capture_sha256') != capture['sha256']
            or review.get('independent_family') != cap[1]
            or not all(isinstance(review.get(k),str) and review[k].strip() for k in keys)
            or ('feed','daily') in forecast_lineage_keys(row, cap[1])):
        raise ValueError('Retrieval-only review unbound or baseline lineage')
    # Reparse the exact supported source; the returned role is provider-reported,
    # not an official starter confirmation. Do not accept supplied parsed values alone.
    cache = {} if parsed_cache is None else parsed_cache
    token=(provider,capture['sha256'],capture['retrieved_at'])
    if token not in cache:
        cache[token] = _parsed(dict(provider=provider,capture=capture,rows=[]),pool,slate,cutoff)
    values, exact = cache[token]
    record = values.get((row['fanduel_id'],'minutes'))
    if not exact or record is None or record[0] != value:
        raise ValueError('Retrieval-only value/date not reproduced from original board')
    basis = record[1]
    if basis[0] == 'conditional_on_playing' or basis[1] is True:
        raise ValueError('Explicit conditional workload is not a retrieval reference')
    role = {'starter listing':'starter','Projected starter':'starter',
            'nonstarter listing':'bench','Projected bench':'bench'}.get(basis[3])
    if role is None:
        raise ValueError('Retrieval-only board has no supported projected role')
    witness = corroborating_workload(row, pool, slate, cutoff, cache)
    observed = dict(timing_basis='retrieval_only',published_at=None,lower_bound=None,
                    last_seen=retrieved.isoformat(),current_sha256=capture['sha256'],
                    raw_reparsed=True,provider_role=role,
                    **({'post_news_workload': witness} if witness else {}))
    return dict(fanduel_id=row['fanduel_id'],player=row['player'],team=row['team'],game=row['game'],
                source=row['source'],minutes=float(value),official=False,starter='',role='',status='',
                registered_review_family=cap[1],independent_group=cap[1],registered_review=review,
                projection_basis='undocumented',forecast_statistic='published_minutes_projection',
                conditional_on_playing=None,published_at=None,observed_at=None,
                retrieved_at=retrieved.isoformat(),timing_basis='retrieval_only',
                observed_freshness=observed,numerical_capture={k:v for k,v in capture.items() if k!='payload_b64'})


def retrieval_review_queue(captures, pool, scored, raw_notes, slate, cutoff):
    """Build an unsigned, exact-source minutes review queue, not scoring approval.

    Expose the actual player/team events behind the conservative native news
    boundary. No automatic inference that a teammate's injury is irrelevant.
    Current official status and native history are context, never extra votes.
    """
    from hashlib import sha256
    import json
    from slate_research import match_public
    from prelock import (REQUIRED, official_state_history, official_changes,
                         review_prelock_evidence, team_opportunity_changes)
    from model import optimizer_pool_report
    from nba_missing_baseline import usable_daily

    cutoff = pd.Timestamp(cutoff)
    if cutoff.tzinfo is None or cutoff.tz_convert('America/New_York').date() != slate:
        raise ValueError('Review queue requires exact aware slate cutoff')
    if not pool.fanduel_id.is_unique or not scored.fanduel_id.is_unique or set(pool.fanduel_id) != set(scored.fanduel_id):
        raise ValueError('Review queue needs one native scored record per exact contest player')
    p = pool.set_index('fanduel_id')
    s = scored.set_index('fanduel_id')
    for col in ('team', 'game', 'salary'):
        if not s[col].sort_index().equals(p[col].sort_index()):
            raise ValueError('Review queue native identity or salary differs from contest')
    matched = match_public(pool, [r for r in raw_notes if r.get('official') is True], slate=slate)
    frame = pd.DataFrame(matched).reindex(columns=sorted(REQUIRED | {'retrieved_at', 'raw_sha256'}))
    official_history = official_state_history(review_prelock_evidence(pool, frame, cutoff), cutoff)
    transitions = official_changes(official_history)
    # Match the experimental native boundary, including first confirmed starters.
    role_events = transitions.loc[transitions.state.map(lambda x: bool(x & {"starter", "bench"})).astype(bool)]
    team_events = pd.concat([team_opportunity_changes(pool, transitions), role_events]).drop_duplicates()
    # Index the already validated history once. The same transition is often
    # emitted in both direct and teammate contexts; avoid repeatedly scanning
    # the full frame while preserving exact state/clock/source filtering.
    history_groups = dict(tuple(official_history.groupby(['fanduel_id', 'observed_at'], sort=False)))
    event_cache = {}
    def event_record(row):
        key = (row.fanduel_id, row.observed_at, frozenset(row.state), bool(row.transition))
        if key in event_cache:
            return event_cache[key]
        group = history_groups.get((row.fanduel_id, row.observed_at), official_history.iloc[:0])
        subset = group.loc[group.status.str.casefold().isin(row.state) |
                           group.starter.str.casefold().isin(row.state)]
        sources = sorted({(r.source, str(r.raw_sha256) if pd.notna(r.raw_sha256) else None,
                           str(r.retrieved_at) if pd.notna(r.retrieved_at) else None)
                          for r in subset.itertuples(index=False)}, key=str)
        result = dict(fanduel_id=row.fanduel_id, player=p.at[row.fanduel_id, 'fanduel_name'],
                    team=p.at[row.fanduel_id, 'team'], game=p.at[row.fanduel_id, 'game'],
                    observed_at=row.observed_at.isoformat(), states=sorted(row.state),
                    transition=bool(row.transition),
                    sources=[dict(source=url, raw_sha256=digest, retrieved_at=seen) for url,digest,seen in sources])
        event_cache[key] = result
        return result
    events_by_team_game = {}
    for row in team_events.itertuples(index=False):
        event = event_record(row)
        events_by_team_game.setdefault((event['team'], event['game']), []).append(event)
    direct_by_player = {pid: [event_record(r) for r in group.itertuples(index=False)]
                        for pid, group in transitions.groupby('fanduel_id')}
    from slate_execution import POLICY
    decisions = optimizer_pool_report(scored, exclude_uncertain=POLICY['NBA']['exclude_low_confidence']).set_index('fanduel_id').solver_decision
    daily_ok = usable_daily(scored); daily_ok.index = scored.fanduel_id
    providers = {'matchwiz': 'MatchWiz', 'nba-house': 'NBA House', 'rotowire': 'RotoWire'}
    records, board_status = [], []
    seen_keys = set()
    def num(value):
        try: value = float(value)
        except (ValueError, TypeError): return None
        return value if math.isfinite(value) else None
    for cap in captures.values():
        provider = providers.get(family_for_provider_url(cap.get('url')))
        if provider is None:
            continue
        seen = stamp(cap.get('retrieved_at'))
        if cap.get('published_at') not in (None, '') or pd.isna(seen) or not cutoff-MAX_LAST_SEEN_AGE <= seen <= cutoff or not verified_bytes(cap, slate, cutoff):
            board_status.append(dict(provider=provider, capture_sha256=cap.get('sha256'), status='not_current_verified_retrieval_only', rows=0)); continue
        values, exact = _parsed(dict(provider=provider, capture=cap, rows=[]), pool, slate, cutoff)
        board_status.append(dict(provider=provider, capture_sha256=cap['sha256'], status='exact_raw_reparse' if exact else 'date_or_raw_reparse_unverified', rows=sum(metric=='minutes' for _,metric in values)))
        if not exact:
            continue
        for (pid, metric), (value, basis) in sorted(values.items()):
            if metric != 'minutes': continue
            k = (provider, pid, cap['sha256'], cap['retrieved_at'])
            if k in seen_keys: continue
            seen_keys.add(k)
            player = s.loc[pid]
            role = {'starter listing':'starter','Projected starter':'starter','nonstarter listing':'bench','Projected bench':'bench'}.get(basis[3])
            baseline, recent, count = map(num, [player.get('projected_minutes'),player.get('recent_mpg'),player.get('history_games')])
            team_events_for_player = events_by_team_game.get((p.at[pid, 'team'], p.at[pid, 'game']), ())
            related = [event for event in team_events_for_player if event['fanduel_id'] != pid]
            direct_events = direct_by_player.get(pid, [])
            actual_clocks = [pd.Timestamp(e['observed_at']) for e in direct_events+related]
            latest = max(actual_clocks).isoformat() if actual_clocks else None
            if basis[0] == 'conditional_on_playing' or basis[1] is True or role is None or not 0 < value <= 48:
                reason = 'unsupported_role_or_forecast_basis'
            elif basis[2] is not None and num(basis[2]) != p.at[pid,'salary']:
                reason = 'provider_salary_mismatch'
            elif decisions.loc[pid] != 'selectable' or not bool(daily_ok.loc[pid]):
                reason = 'native_status_or_baseline_hold'
            elif count is None or count < 3 or recent is None or abs(value-recent)>4:
                reason = 'needs_historical_workload_corroboration'
            elif player.get('prelock_starter') in {'starter','bench'} and player.get('prelock_starter') != role:
                reason = 'confirmed_role_conflict'
            elif baseline is None or baseline<=0 or abs(value-baseline)<=2:
                reason = 'no_material_minutes_difference'
            elif latest is not None:
                reason = 'review_actual_player_or_team_event_and_current_workload'
            else:
                reason = 'review_bounded_retrieval_reference'
            rid = sha256(json.dumps(k, separators=(',',':')).encode()).hexdigest()
            records.append(dict(review_id=rid, provider=provider, fanduel_id=pid, player=p.at[pid,'fanduel_name'],
                team=p.at[pid,'team'],game=p.at[pid,'game'],salary=int(p.at[pid,'salary']),metric='minutes',value=value,
                source=cap['url'],platform='FanDuel',slate_date=slate.isoformat(),published_at=None,
                retrieved_at=cap['retrieved_at'],capture_sha256=cap['sha256'],provider_role=role,
                projection_basis='undocumented',forecast_statistic='published_minutes_projection',conditional_on_playing=None,
                daily_minutes=baseline,recent_minutes=recent,history_games=count,prelock_status=str(player.get('prelock_status')) if pd.notna(player.get('prelock_status')) else '',
                prelock_starter=str(player.get('prelock_starter')) if pd.notna(player.get('prelock_starter')) else '',native_solver_decision=str(decisions.loc[pid]),
                latest_known_news=latest,direct_events=direct_events,teammate_events=related,disposition=reason,
                proposed_agreement_decision='retrieval_role_review',review_only=True,scoring_admission=False))
    _prepare_workload_witnesses(records, captures, pool, slate, cutoff)
    return dict(slate_date=slate.isoformat(),cutoff=cutoff.isoformat(),review_only=True,
                automatic_scoring_admissions=0,boards=board_status,rows=records)


RETRIEVAL_REVIEW_FIELDS = ('reviewer', 'reason', 'basis_evidence', 'lineage_evidence', 'access_evidence',
                           'role_evidence', 'cache_and_update_evidence', 'workload_evidence', 'daily_conflict_evidence')


REUSABLE_PROVIDER_FIELDS = ('basis_evidence', 'lineage_evidence', 'access_evidence')


def _provider_review_records(raw, cutoff):
    """Authenticate reusable review documentation without granting any player approval."""
    from hashlib import sha256
    import json
    import re

    if raw is None:
        return {}
    if not 0 < len(raw) <= 1024 * 1024:
        raise ValueError('Reusable provider evidence exceeds the bounded upload size')
    packet = json.loads(raw)
    if (not isinstance(packet, dict) or set(packet) != {'version', 'records'}
            or type(packet['version']) is not int or packet['version'] != 1
            or not isinstance(packet['records'], list)):
        raise ValueError('Invalid reusable provider evidence packet')
    records = {}
    for row in packet['records']:
        required = {'id', 'provider', 'source', 'metric', 'platform', 'valid_from', 'valid_until',
                    'reviewed_at', 'reviewer', 'document', *REUSABLE_PROVIDER_FIELDS}
        if not isinstance(row, dict) or set(row) != required or not isinstance(row['id'], str):
            raise ValueError('Invalid reusable provider review record')
        identity = row['id']
        provider = row['provider']
        start, end, reviewed = (stamp(row[key]) for key in ('valid_from', 'valid_until', 'reviewed_at'))
        if (not re.fullmatch('[a-f0-9]{64}', identity) or identity in records
                or provider not in {'MatchWiz', 'NBA House', 'RotoWire'}
                or family_for_provider_url(row['source']) != CAPABILITIES[provider][1]
                or (row['metric'], row['platform']) != ('minutes', 'FanDuel')
                or not start <= reviewed <= cutoff or not start < end
                or any(not isinstance(row[key], str) or not row[key].strip()
                       for key in ('reviewer', 'document', *REUSABLE_PROVIDER_FIELDS))):
            raise ValueError('Unbound, invalid or duplicate reusable provider evidence')
        document = row['document'].encode()
        # Bind the statements, authority and validity window as well as the source text.
        binding = {key: value for key, value in row.items() if key not in {'id', 'document'}}
        binding['document_sha256'] = sha256(document).hexdigest()
        expected = sha256(json.dumps(binding, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()
        if expected != identity:
            raise ValueError('Reusable review does not match its content address')
        records[identity] = (row, start, end, reviewed)
    return records


def _validated_retrieval_queue(queue_bytes, slate, cutoff, queue_scoring_cutoff):
    """Shared identity and time checks; no decision or source approval."""
    from hashlib import sha256
    import json
    q = json.loads(queue_bytes)
    now = pd.Timestamp(cutoff)
    if not isinstance(q, dict):
        raise ValueError('Invalid saved workload review queue')
    qclock = stamp(q.get('cutoff'))
    if (not isinstance(q, dict) or q.get('review_only') is not True
            or q.get('automatic_scoring_admissions') != 0 or q.get('slate_date') != slate.isoformat()
            or now.tzinfo is None or pd.isna(qclock) or qclock != stamp(queue_scoring_cutoff)
            or not now - MAX_LAST_SEEN_AGE <= qclock <= now
            or not isinstance(q.get('rows'), list)):
        raise ValueError('Retrieval decisions require a current exact-slate saved unsigned review queue')
    qhash = sha256(queue_bytes).hexdigest()
    choices = {}
    for row in q['rows']:
        if not isinstance(row, dict) or row.get('review_id') in choices:
            raise ValueError('Duplicate or invalid saved workload review ID')
        token = row.get('review_id')
        key = (row.get('provider'), row.get('fanduel_id'), row.get('capture_sha256'), row.get('retrieved_at'))
        if token != sha256(json.dumps(key, separators=(',', ':')).encode()).hexdigest():
            raise ValueError('Saved workload review identity is not bound to the original capture')
        choices[token] = row
    return qclock, qhash, choices


def retrieval_decision_template(queue_bytes, slate, cutoff, *, queue_scoring_cutoff):
    """Unsigned blank reviewer template, never an approval or scoring input by itself."""
    from csv import DictWriter
    from io import StringIO
    import json

    _, qhash, choices = _validated_retrieval_queue(queue_bytes, slate, cutoff, queue_scoring_cutoff)
    # Only display context from the saved queue. No default approval, clock,
    # lineage statement, or corroboration is manufactured.
    context = ('fanduel_id','player','team','game','provider','value','daily_minutes',
               'recent_minutes','history_games','provider_role','prelock_starter','prelock_status',
               'disposition','native_solver_decision','latest_known_news','source','capture_sha256','retrieved_at',
               'workload_witness_candidates','workload_witness_holds')
    fields = ('queue_sha256','review_id','decision','reviewed_at',*RETRIEVAL_REVIEW_FIELDS,
              'corroborating_capture_sha256','post_news_workload_evidence','provider_review_id',*context)
    buf = StringIO(newline='')
    writer = DictWriter(buf,fieldnames=fields,lineterminator='\n')
    writer.writeheader()
    def display(value):
        if isinstance(value, list):
            return json.dumps(value, sort_keys=True, separators=(',', ':'))
        # Prevent spreadsheet interpretation of any source-provided text as a formula.
        if isinstance(value,str) and value.lstrip().startswith(('=','+','-','@')):
            return "'"+value
        return value
    for token,row in choices.items():
        writer.writerow(dict(queue_sha256=qhash,review_id=token,
                             **{key:display(row.get(key)) for key in context}))
    return buf.getvalue().encode('utf-8')


def prepare_retrieval_decisions(decision_bytes, queue_bytes, captures, contest, daily, slate, cutoff, *, queue_scoring_cutoff, provider_review_bytes=None):
    """Convert explicitly reviewed saved queue rows to the existing typed agreement upload.

    No row is automatically approved. Require the exact queue digest and original
    current capture identity, preserve unknown publication, and let the ordinary
    native intake independently reparse source bytes and recheck availability/news.
    The saved queue is review context, not authority for current eligibility.
    """
    from csv import DictReader
    from io import StringIO
    from hashlib import sha256
    import json
    from nba_reviewed_agreement import review_scope
    from slate_research import PROPSIMS

    now = pd.Timestamp(cutoff)
    qclock, qhash, choices = _validated_retrieval_queue(queue_bytes, slate, cutoff, queue_scoring_cutoff)
    # A repeated byte digest at a different observation time is not the same review.
    def current_capture(digest, *, source=None, retrieved=None):
        matches = [c for c in captures.values() if c.get('sha256') == digest
                   and (source is None or c.get('url') == source)
                   and (retrieved is None or c.get('retrieved_at') == retrieved)]
        if len(matches) != 1 or not verified_bytes(matches[0], slate, now):
            raise ValueError('Approved workload review lacks one exact verified current capture')
        return matches[0]

    packet = dict(review_scope(contest, daily, slate), rows=[], capture_payloads={},
                  retrieval_queue_sha256=qhash, retrieval_decisions_sha256=sha256(decision_bytes).hexdigest())
    provider_records = _provider_review_records(provider_review_bytes, now)
    if provider_review_bytes is not None:
        packet['retrieval_provider_evidence_sha256'] = sha256(provider_review_bytes).hexdigest()
    required = RETRIEVAL_REVIEW_FIELDS
    reader = DictReader(StringIO(decision_bytes.decode('utf-8-sig')))
    if (reader.fieldnames is None or len(reader.fieldnames) != len(set(reader.fieldnames))
            or not {'queue_sha256','review_id','decision','reviewed_at', *required} <= set(reader.fieldnames)):
        raise ValueError('Retrieval decision CSV lacks required unique review fields')
    seen = set()
    for d in reader:
        token, action = d.get('review_id'), d.get('decision')
        if None in d or token not in choices or token in seen or d.get('queue_sha256') != qhash:
            raise ValueError('Decision does not match exactly one saved workload review and queue digest')
        seen.add(token)
        if action in ('', 'hold'):
            continue
        row = choices[token]
        checked = stamp(d.get('reviewed_at'))
        reference = (d.get('provider_review_id') or '').strip()
        if reference:
            bound = provider_records.get(reference)
            if bound is None:
                raise ValueError('Unknown reusable provider review ID')
            shared, valid_from, valid_until, reviewed_at = bound
            if (any(shared[k] != row.get(k) for k in ('provider', 'source', 'metric', 'platform'))
                    or not valid_from <= stamp(row['retrieved_at']) <= checked <= now < valid_until
                    or not reviewed_at <= checked):
                raise ValueError('Reusable provider review has a different scope or has expired')
            for field in REUSABLE_PROVIDER_FIELDS:
                supplied = (d.get(field) or '').strip()
                if supplied and supplied != shared[field]:
                    raise ValueError('Player review contradicts reusable provider evidence')
                d[field] = shared[field]
        if (action != 'approve' or row.get('disposition') not in {'review_bounded_retrieval_reference',
                    'review_actual_player_or_team_event_and_current_workload'}
                or row.get('review_only') is not True or row.get('scoring_admission') is not False
                or row.get('native_solver_decision') != 'selectable' or row.get('metric') != 'minutes'
                or row.get('slate_date') != slate.isoformat() or row.get('published_at') is not None
                or pd.isna(checked) or not qclock <= checked <= now
                or any(not (d.get(k) or '').strip() for k in required)):
            raise ValueError('Workload approval is incomplete, held, or outside its review window')
        cap = current_capture(row['capture_sha256'], source=row['source'], retrieved=row['retrieved_at'])
        witness_hash = (d.get('corroborating_capture_sha256') or '').strip()
        witness_reason = (d.get('post_news_workload_evidence') or '').strip()
        if row.get('latest_known_news') is not None and (not witness_hash or not witness_reason):
            raise ValueError('A known player/team event requires explicitly reviewed dated workload corroboration')
        witness = None
        if witness_hash or witness_reason:
            if not witness_hash or not witness_reason:
                raise ValueError('Incomplete post-news workload witness review')
            witness = current_capture(witness_hash, source=PROPSIMS)
        provider = row['provider']
        if provider not in {'MatchWiz','NBA House','RotoWire'}:
            raise ValueError('Unsupported workload review provider')
        review = dict(decision='verified_current_slate_metric', agreement_decision='retrieval_role_review',
                      reviewed_at=checked.isoformat(), provider=provider, metric='minutes',
                      fanduel_id=row['fanduel_id'], value=row['value'], capture_sha256=cap['sha256'],
                      independent_family=CAPABILITIES[provider][1], reviewer=d['reviewer'], reason=d['reason'],
                      basis_evidence=d['basis_evidence'], lineage_evidence=d['lineage_evidence'],
                      permitted_access_evidence=d['access_evidence'], role_and_availability_evidence=d['role_evidence'],
                      cache_and_update_evidence=d['cache_and_update_evidence'], workload_evidence=d['workload_evidence'],
                      daily_conflict_evidence=d['daily_conflict_evidence'], retrieval_review_id=token,
                      retrieval_queue_sha256=qhash)
        if reference:
            review['provider_review_id'] = reference
        typed = {k:row[k] for k in ('fanduel_id','player','team','game','salary','provider','source','metric','platform',
                    'slate_date','value','published_at','projection_basis','forecast_statistic','conditional_on_playing')}
        typed.update(review=review, numerical_capture={k:v for k,v in cap.items() if k!='payload_b64'})
        packet['capture_payloads'][cap['sha256']] = cap['payload_b64']
        if witness is not None:
            review['post_news_workload_evidence'] = witness_reason
            typed['corroborating_capture'] = {k:v for k,v in witness.items() if k!='payload_b64'}
            packet['capture_payloads'][witness['sha256']] = witness['payload_b64']
        packet['rows'].append(typed)
    return packet
