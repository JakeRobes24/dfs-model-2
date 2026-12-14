"""Explicit, original-byte NFL mean projection review for native gap scoring."""
from base64 import b64decode
from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
import json
from statistics import median
from urllib.parse import urlsplit

from cross_slate_identity import contest_identity_review, nfl_contest_name_keys
from evidence import numerical_forecast_definition
from nfl_daily_audit import game, norm, team
from nfl_public_projection_reference import FOURFORFOUR_HTML, NFL_HTML_CAPTURES
from nfl_projection_review import nonempty, stamp
from nfl_reference_coverage import valid_points
from nfl_roster_evidence import provisional_player
from provider_identity import provider_family, upstream_key
from slate_execution import POLICY


MAX_RESPONSE = 2 * 1024 * 1024
SCORE_BASIS = {
    'scoring': 'FanDuel',
    'forecast_statistic': 'mean',
    'availability_basis': 'unconditional',
}
PUBLISHED_BASIS = dict(scoring='FanDuel', forecast_statistic='published_fd_projection',
                       availability_basis='undocumented')
# These registered origins can be reviewed only when their original structured
# export satisfies this parser. This does not assert that they offer that export
# or that captured public reference pages qualify.
REVIEWED_EXPORT_ORIGINS = {
    '4for4.com': '4for4',
    'dailyfantasyfuel.com': 'daily-fantasy-fuel',
    'fantasysharks.com': 'fantasysharks',
    'rotowire.com': 'rotowire',
    'rotogrinders.com': 'rotogrinders',
    'lineupexperts.com': 'lineupexperts',
    'fantasyteamadvisors.com': 'fantasyteamadvisors',
    'fantasypoints.com': 'fantasypoints',
    'fantasypointsdata.com': 'fantasypoints',
    'fftoday.com': 'ff-today',
    'thefantasyfootballers.com': 'fantasy-footballers',
    'sportsdata.io': 'sportsdataio',
    'stat-api.com': 'rotoql-stat-api',
    'dfs.studio': 'dfs-studio',
    'footballguys.com': 'footballguys',
}


def _baseline_lineage(value):
    return upstream_key(value) == 'daily'


def _capture(record, scope, cutoff, audit):
    address = urlsplit(record['source'])
    origin = (address.hostname or '').removeprefix('www.')
    if (address.scheme != 'https' or not origin or address.username or address.password
            or address.port not in (None, 443) or address.fragment):
        raise ValueError('invalid_capture_source')
    if _baseline_lineage(origin):
        raise ValueError('baseline_lineage')
    family = REVIEWED_EXPORT_ORIGINS.get(origin)
    if family is None:
        raise ValueError('unsupported_original_export_origin')
    observed = stamp(record['observed_at'])
    if observed > cutoff:
        raise ValueError('future_capture')
    token = record['sha256']
    encoded = record['payload_b64']
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_RESPONSE + 2) // 3):
        raise ValueError('invalid_capture_bytes')
    raw = b64decode(encoded, validate=True)
    if not raw or len(raw) > MAX_RESPONSE or sha256(raw).hexdigest() != token:
        raise ValueError('invalid_capture_bytes')
    capture_format = record.get('format')
    if capture_format in NFL_HTML_CAPTURES:
        if capture_format != FOURFORFOUR_HTML and record.get('slate_date') != scope['slate_date']:
            raise ValueError('capture_scope_mismatch')
        published, matches = NFL_HTML_CAPTURES[capture_format](raw, record, audit)
        if published is not None and published > observed:
            raise ValueError('publication_after_retrieval')
        groups = defaultdict(list)
        for player, row in matches:
            pid = player['player_id']
            groups[pid].append(dict(row, player_id=pid, salary=player['salary'],
                                    provider_player_id=row['provider_player'].rstrip('/').rsplit('/', 1)[-1]))
        return dict(token=token, source=record['source'], origin=origin, family=family,
                    observed=observed, published=published.isoformat() if published is not None else None, rows=groups,
                    declared_basis=PUBLISHED_BASIS if published is None else None,
                    original_format=capture_format)
    if capture_format not in (None, 'provider_json'):
        raise ValueError('unsupported_original_capture_format')
    document = json.loads(raw)
    if not isinstance(document, dict) or any(document.get(k) != v for k, v in scope.items()):
        raise ValueError('capture_scope_mismatch')
    if document.get('source_url') != record['source']:
        raise ValueError('capture_source_mismatch')
    documented_mean = all(document.get(k) == v for k, v in SCORE_BASIS.items())
    generic_projection = (document.get('scoring') == 'FanDuel'
                          and document.get('forecast_statistic') in (None, 'projection', 'published_fd_projection')
                          and document.get('availability_basis') in (None, 'unknown', 'undocumented')
                          and document.get('conditional_on_playing') in (None, False))
    if not (documented_mean or generic_projection):
        raise ValueError('incompatible_forecast_basis')
    groups = defaultdict(list)
    for row in document['rows']:
        if isinstance(row, dict) and isinstance(row.get('player_id'), str):
            groups[row['player_id']].append(row)
    published = document.get('published_at')
    if published is not None and stamp(published) > observed:
        raise ValueError('publication_after_retrieval')
    return dict(token=token, source=record['source'], origin=origin, family=family,
                observed=observed, published=published, rows=groups,
                declared_basis=SCORE_BASIS if documented_mean else PUBLISHED_BASIS)


def _value(capture, player):
    pid = player['player_id']
    rows = capture['rows'].get(pid, ())
    if len(rows) != 1:
        raise ValueError('missing_or_ambiguous_source_identity')
    row = rows[0]
    if (norm(row.get('player', '')) not in nfl_contest_name_keys(player) or team(row.get('team')) != team(player['team'])
            or game(row.get('game')) != game(player['game']) or row.get('position') not in player['positions']
            or type(row.get('salary')) is not int or row['salary'] != player['salary']):
        raise ValueError('source_identity_or_salary_mismatch')
    if capture['identities'].get(pid) != 'matched_exact_identity':
        raise ValueError('missing_or_conflicting_provider_identity')
    acceptable = (dict(scoring=('FanDuel',), forecast_statistic=('projection', 'published_fd_projection'),
                       availability_basis=('unknown', 'undocumented'))
                  if capture.get('declared_basis') == PUBLISHED_BASIS else {k: (v,) for k,v in SCORE_BASIS.items()})
    if (any(row.get(k) not in (None, *allowed) for k, allowed in acceptable.items())
            or row.get('conditional_on_playing') not in (None, False)):
        raise ValueError('incompatible_forecast_basis')
    if any(row.get(field) not in (None, capture['published']) for field in ('published_at', 'asof_utc')):
        raise ValueError('conflicting_publication_clock')
    if not valid_points(row.get('projection_fd')):
        raise ValueError('invalid_projection')
    return row


def _team_news(players, evidence, roster):
    """Only verified launches of a new availability state create a boundary."""
    official_rows = {r['player_id']: r for r in roster['rows']}
    rejected = {(r['player_id'], r['record_id']) for r in roster['rejected']}
    versions = defaultdict(list)
    for row in evidence:
        if (row.get('player_id') in official_rows
                and (row['player_id'], row.get('record_id')) not in rejected):
            versions[row['player_id']].append(row)
    news = {}
    for player in players:
        pid, key = player['player_id'], (player['team'], player['game'])
        initial = player['status']
        if initial in {'out', 'inactive', 'ir', 'suspended'}:
            prior = 'inactive'
        elif initial in {'q', 'questionable', 'd', 'doubtful', 'p', 'probable'}:
            prior = None
        else:
            prior = 'active'
        by_time = defaultdict(set)
        for row in versions[pid]:
            by_time[stamp(row['published_at'])].add(row['status'])
        for when, current in sorted(by_time.items()):
            changed = current != {prior}
            prior = next(iter(current)) if len(current) == 1 else None
            if changed and (key not in news or when > news[key]):
                news[key] = when
    return news


def _reviewed_value(row, player, captures, freshness_start, news_cutoff):
    if (row.get('permission_reviewed') is not True or row.get('independence_reviewed') is not True
            or row.get('original_export_reviewed') is not True
            or any(not nonempty(row.get(k)) for k in ('reviewer', 'source_family', 'basis_evidence',
                                                      'lineage_evidence', 'role_evidence', 'original_export_evidence'))):
        raise ValueError('missing_source_review')
    basis = PUBLISHED_BASIS if row.get('forecast_statistic') == PUBLISHED_BASIS['forecast_statistic'] else SCORE_BASIS
    definition = numerical_forecast_definition('projection_fd', row.get('forecast_statistic'),
                                               row.get('availability_basis'), row.get('conditional_on_playing'))
    if any(row.get(k) != v for k, v in basis.items()) or definition['conditional_on_playing']:
        raise ValueError('incompatible_forecast_basis')
    family = provider_family(row['source_family']) or row['source_family'].strip().casefold()
    capture = captures[row['capture_sha256']]
    if family != capture['family']:
        raise ValueError('source_family_origin_mismatch')
    if capture.get('declared_basis') not in (None, basis):
        raise ValueError('incompatible_forecast_basis')
    if basis is PUBLISHED_BASIS and ((capture.get('declared_basis') != PUBLISHED_BASIS and
            capture.get('original_format') not in NFL_HTML_CAPTURES)
            or not all(nonempty(row.get(k)) for k in ('comparability_evidence', 'workload_evidence'))):
        raise ValueError('published_projection_requires_original_board_and_workload_review')
    lineages = row.get('projection_lineages')
    if (not isinstance(lineages, list) or not lineages
            or any(not nonempty(item) or not norm(item) or _baseline_lineage(item)
                   or norm(item) in {'unknown', 'unverified'} for item in lineages)):
        raise ValueError('unverified_independent_lineage')
    source_row = _value(capture, player)
    if basis is PUBLISHED_BASIS and norm(source_row.get('provider_injury_note') or '') in {
            'out', 'inactive', 'ir', 'injuredreserve', 'doubtful', 'questionable', 'q', 'd', 'o'}:
        raise ValueError('published_projection_has_unresolved_source_availability')
    value = source_row['projection_fd']
    if 'captured_projection_fd' in row and row['captured_projection_fd'] != value:
        raise ValueError('review_value_differs_from_original')
    published = capture['published']
    prior_token = row.get('prior_capture_sha256')
    if published is not None:
        lower = stamp(published)
        timing = 'provider_publication'
    else:
        if prior_token is None:
            raise ValueError('missing_verified_change_interval')
        prior = captures[prior_token]
        previous = _value(prior, player)
        if (prior['source'] != capture['source'] or prior['token'] == capture['token']
                or not prior['observed'] < capture['observed'] or previous['projection_fd'] == value
                or previous['provider_player_id'] != source_row['provider_player_id']):
            raise ValueError('missing_verified_change_interval')
        lower = prior['observed']
        timing = 'observed_value_change'
    if lower < freshness_start:
        raise ValueError('stale_forecast_or_change_boundary')
    if news_cutoff is not None and lower <= news_cutoff:
        raise ValueError('predates_official_team_news')
    return dict(source=capture['source'], source_family=family, source_record_id=capture['token'],
                source_origin=capture['origin'], projection_fd=value, published_at=published,
                provider_player_id=source_row['provider_player_id'],
                observed_at=capture['observed'].isoformat(), freshness_basis=timing,
                freshness_lower_bound=lower.isoformat(), prior_capture_sha256=prior_token,
                reviewer=row['reviewer'], basis_evidence=row['basis_evidence'],
                lineage_evidence=row['lineage_evidence'], role_evidence=row['role_evidence'],
                projection_lineages=sorted({upstream_key(item) for item in lineages}),
                original_export_evidence=row['original_export_evidence'],
                provenance='operator_reviewed_original_export',
                **(dict(PUBLISHED_BASIS, comparability_evidence=row['comparability_evidence'],
                        workload_evidence=row['workload_evidence'], forecast_definition=definition)
                   if basis is PUBLISHED_BASIS else {}),
                **({'original_format': capture['original_format'],
                    'provider_components': source_row['components']}
                   if 'original_format' in capture else {}))


def review_nfl_mean_gaps(audit, bundle, *, cutoff_utc, slate_date, roster_evidence, roster,
                        pre_report_provisional=False):
    """Reparse original FD means for explicit active gaps or reviewed baselines.

    This offline check binds exact export bytes, scope, and the reviewed source.
    Provider authentication and access permission are operator-reviewed provenance.
    Native provider exports and verified FanDuel boards are reparsed from
    the preserved bytes. A parsed bridge summary alone is insufficient.
    """
    cutoff = stamp(cutoff_utc)
    scope = dict(contest_id=audit['contest_id'], slate_date=slate_date)
    if (not isinstance(bundle, dict) or any(bundle.get(k) != v for k, v in scope.items())
            or any(bundle.get(k) != audit[k] for k in ('contest_sha256', 'daily_sha256'))
            or bundle.get('cutoff_utc') != cutoff_utc):
        raise ValueError('Reviewed NFL source bundle scope or cutoff mismatch')
    if roster is None:
        raise ValueError('Reviewed NFL evidence requires explicit game-day roster evidence')
    players = {p['player_id']: p for p in audit['players']}
    baseline_reviews = {}
    for decision in bundle.get('baseline_reviews', []):
        pid = decision.get('player_id')
        if (pid not in players or pid in baseline_reviews or decision.get('decision') not in
                {'use_reviewed_mean', 'use_reviewed_projection'}
                or not valid_points(decision.get('daily_fd'))
                or decision['daily_fd'] != players[pid]['projection_fd']
                or not isinstance(decision.get('source_record_ids'), list)
                or not all(nonempty(decision.get(k)) for k in ('reviewer', 'reason'))):
            raise ValueError('Invalid NFL baseline review or changed original DAILY projection')
        baseline_reviews[pid] = decision
    status = {r['player_id']: r['decision'] for r in roster['rows']}
    news = _team_news(players.values(), roster_evidence, roster)
    freshness_start = cutoff - timedelta(hours=POLICY['NFL']['source_max_age_hours'])
    captures, rejected, values = {}, [], defaultdict(list)
    seen = set()
    for record in bundle['captures']:
        token = record['sha256']
        if token in seen:
            raise ValueError('Duplicate original NFL capture digest')
        seen.add(token)
        try:
            captures[token] = _capture(record, scope, cutoff, audit)
        except (KeyError, TypeError, ValueError) as exc:
            rejected.append(dict(capture_sha256=token, reason=str(exc)))
    observed = []
    for capture in captures.values():
        capture['identities'] = {}
        for rows in capture['rows'].values():
            if len(rows) != 1:
                continue
            row = rows[0]
            observed.append(dict(row, fanduel_id=row['player_id'], source=capture['source'],
                                 source_family=capture['family'], raw_sha256=capture['token'],
                                 retrieved_at=capture['observed'], slate_date=slate_date))
    identities = contest_identity_review('NFL', [dict(p, fanduel_id=pid) for pid, p in players.items()],
                                         observed, slate=date.fromisoformat(slate_date), cutoff=cutoff)
    for identity in identities:
        captures[identity['raw_sha256']]['identities'][identity['player_id']] = identity['identity_review']
    for row in bundle['rows']:
        pid = row.get('player_id')
        player = players.get(pid)
        try:
            if player is None:
                raise ValueError('unknown_contest_player')
            if player['projection_fd'] is not None and pid not in baseline_reviews:
                raise ValueError('baseline_score_already_available')
            if status[pid] != 'confirmed_active':
                if not pre_report_provisional:
                    raise ValueError('requires_confirmed_active')
                if not provisional_player(player, status[pid]):
                    raise ValueError('provisional_availability_hold')
            key = player['team'], player['game']
            reviewed = _reviewed_value(row, player, captures, freshness_start, news.get(key))
            values[pid].append(reviewed)
        except (KeyError, TypeError, ValueError) as exc:
            reason = 'unknown_or_rejected_capture' if isinstance(exc, KeyError) else str(exc)
            rejected.append(dict(player_id=pid, capture_sha256=row.get('capture_sha256'), reason=reason))
    approvals = {}
    for row in bundle.get('moderate_reviews', []):
        pid = row.get('player_id')
        if (pid not in players or pid in approvals or not nonempty(row.get('reason'))
                or not nonempty(row.get('reviewer')) or not isinstance(row.get('source_record_ids'), list)):
            raise ValueError('Invalid documented moderate NFL evidence review')
        approvals[pid] = row
    rows = {}
    for pid, group in values.items():
        families, origins = defaultdict(list), defaultdict(set)
        for item in group:
            families[item['source_family']].append(item)
            origins[item['source_origin']].add(item['source_record_id'])
        distinct = []
        conflict = any(len(records) != 1 for records in origins.values())
        for items in families.values():
            if len({(i['projection_fd'], i['source_origin'], i['source_record_id']) for i in items}) > 1:
                conflict = True
            distinct.append(items[0])
        lineages = [lineage for item in distinct for lineage in item['projection_lineages']]
        shared_lineage = len(lineages) != len(set(lineages))
        samples = [value['projection_fd'] for value in distinct]
        spread = max(samples) - min(samples)
        published_count = sum(item.get('forecast_statistic') == PUBLISHED_BASIS['forecast_statistic']
                              for item in distinct)
        approval = approvals.get(pid)
        reviewed = approval and sorted(approval['source_record_ids']) == sorted(
            item['source_record_id'] for item in distinct)
        decision = ('conflicting_or_duplicate_family' if conflict else
                    'shared_projection_lineage' if shared_lineage else
                    'insufficient_independent_families' if len(samples) < 2 else
                    'strong_agreement' if spread <= 2 else
                    'moderate_agreement_reviewed' if spread <= 4 and reviewed else
                    'moderate_agreement_needs_review' if spread <= 4 else
                    'deeper_disagreement_reviewed' if reviewed and nonempty(approval.get('disagreement_evidence'))
                    else 'heightened_scrutiny_required')
        if published_count and decision in {'strong_agreement', 'moderate_agreement_reviewed',
                                             'moderate_agreement_needs_review', 'deeper_disagreement_reviewed',
                                             'heightened_scrutiny_required'}:
            if pid in baseline_reviews:
                decision = ('strong_published_projection_consensus' if spread <= 2 and
                            baseline_reviews[pid]['decision'] == 'use_reviewed_projection' else
                            'published_projection_requires_strong_agreement_and_daily_baseline')
            elif published_count != len(distinct):
                decision = 'published_projection_gap_incompatible_forecast_definitions'
            elif spread <= 2 or reviewed and nonempty(approval.get('disagreement_evidence')):
                decision = 'reviewed_published_projection_gap'
            else:
                decision = 'published_projection_gap_requires_documented_spread'
        qualified = decision in {'strong_agreement', 'moderate_agreement_reviewed', 'deeper_disagreement_reviewed',
                                 'strong_published_projection_consensus', 'reviewed_published_projection_gap'}
        if pid in baseline_reviews:
            baseline = baseline_reviews[pid]
            expected_ids = sorted(item['source_record_id'] for item in distinct)
            value = median(samples) if qualified else None
            if qualified and (not all(isinstance(k, str) for k in baseline['source_record_ids'])
                              or sorted(baseline['source_record_ids']) != expected_ids):
                decision, value = 'baseline_review_source_binding_failed', None
            elif qualified and abs(value - baseline['daily_fd']) > 4 and not nonempty(
                    baseline.get('daily_conflict_evidence')):
                decision, value = 'baseline_disagreement_requires_deeper_review', None
            rows[pid] = dict(decision=decision, spread_fd=spread, source_records=distinct,
                             moderate_review=approval if reviewed else None, baseline_review=baseline,
                             reviewed_gap_fd=None, reviewed_baseline_fd=value)
            continue
        rows[pid] = dict(decision=decision, spread_fd=spread, source_records=distinct,
                         moderate_review=approval if reviewed else None,
                         reviewed_gap_fd=median(samples) if qualified else None)
    return dict(rows=rows, rejected_evidence=rejected)
