"""Bounded experimental agreement for DAILY-backed NBA forecasts."""
from collections import defaultdict
from math import isfinite
from statistics import median
import json
import re

import pandas as pd

from evidence import numerical_forecast_definition, publication_times
from nba_missing_baseline import apply_reviewed_missing_baseline, usable_daily
from prelock import independent_workload_median
from provider_identity import deduplicate_forecasts, forecast_lineage_keys, upstream_key
from research_admission import (compatible_group, event_freshness, exact_records, load_policy, operator_review,
                                supported_rate)


STRONG = 0.40
REASONABLE = 0.20
UNDOCUMENTED = 0.10
UNCERTAIN = {'o', 'out', 'd', 'doubtful', 'q', 'questionable', 'gtd', 'inactive', 'suspended'}
UNKNOWN = {'', 'unknown', 'unspecified', 'unverified', 'undocumented'}
EXPECTATION = {'mean', 'expected_value', 'expected_points', 'expected_minutes', 'average'}
PUBLISHED_FD_PROJECTION = 'published_fd_projection'
GAP_ROLE_REVIEW = 'recover_missing_daily_role_review'


def _tag(value):
    return str(value).strip().casefold().replace(' ', '_') if value is not None else ''


def _number(value):
    try:
        return float(value) if not isinstance(value, bool) else float('nan')
    except (TypeError, ValueError, OverflowError):
        return float('nan')


def _vote(row, channel, family, as_of, news, *, reviewed=False, gap_reparsed=False, age_review=False):
    supplied_capture = row.get('numerical_capture')
    if supplied_capture is None and reviewed:
        supplied_capture = row.get('reviewed_capture')
    capture = supplied_capture if isinstance(supplied_capture, dict) else {}
    value = _number(row.get(channel))
    basis = _tag(row.get('projection_basis') or capture.get('projection_basis'))
    statistic = _tag(row.get('forecast_statistic') or capture.get('forecast_statistic'))
    definition = numerical_forecast_definition(channel, statistic or None, basis or None, row.get('conditional_on_playing'))
    expectation = (definition['kind'] == 'expected_mean' if channel == 'points'
                   else statistic in EXPECTATION)
    explicit_publication = row.get('published_at')
    captured_publication = capture.get('published_at')
    published, retrieved, capture_time, direct_clock, captured_clock = publication_times(pd.Series([
        explicit_publication or captured_publication, row.get('retrieved_at') or capture.get('retrieved_at'),
        capture.get('retrieved_at'), explicit_publication, captured_publication,
    ]))
    # Legacy DFF/RotoGrinders rows carried an unconditional label together
    # with a false attestation. The label never upgrades the documentation.
    verified = (basis == 'unconditional' and (reviewed or row.get('fallback_basis_attested') is not False)
                and expectation)
    comparable = (reviewed and channel == 'points' and statistic == PUBLISHED_FD_PROJECTION
                  and basis == 'undocumented' and all(str(row['registered_review'].get(key) or '').strip()
                    for key in ('comparability_evidence', 'workload_evidence')))
    probability = _number(row.get('play_probability'))
    witness = (channel == 'points' and family == 'propsims' and statistic == 'overall_median'
               and basis == 'unconditional' and row.get('fallback_basis_attested') is not False
               and 0.95 <= probability <= 1)
    report = dict(source=row['source'], family=family, value=float(value) if isfinite(value) else None,
                  published_at=published.isoformat() if pd.notna(published) else None,
                  retrieved_at=retrieved.isoformat() if pd.notna(retrieved) else None,
                  capture_sha256=capture.get('sha256') or row.get('capture_sha256') or row.get('raw_sha256'),
                  basis=basis or 'undocumented',
                  statistic=statistic or 'undocumented', documented_expectation=verified,
                  play_probability=float(probability) if isfinite(probability) else None,
                  role='corroboration_only' if witness else 'estimate')
    if 'projection_lineages' in row:
        report['projection_lineages'] = row['projection_lineages']
    if comparable:
        report['reviewed_published_projection'] = True
        report['forecast_definition'] = definition
    expected_url = (f"{row['source']}/{as_of.date().isoformat()}" if family == 'nba-house' and not reviewed else row['source'])
    timing_basis = row.get('timing_basis', 'publication') if reviewed else 'publication'
    observed = row.get('observed_freshness') if reviewed else None
    freshness_bound = published
    if observed is not None:
        lower = observed.get('lower_bound') if timing_basis == 'observed_change_window' else None
        freshness_bound = publication_times(pd.Series([lower])).iloc[0]
    if reviewed:
        report.update(forecast_definition=definition, timing_basis=timing_basis, freshness_lower_bound=(
            freshness_bound.isoformat() if pd.notna(freshness_bound) and observed is not None else None),
            observed_freshness=observed, review=row['registered_review'])
    if reviewed and gap_reparsed and row.get('gap_review_reparsed') is True:
        report['gap_review_reparsed'] = True
    if reviewed and timing_basis == 'retrieval_only':
        # This is deliberately not an expected-mean vote. It is only considered
        # by the bounded workload reference path below. Unknown update time stays null.
        report.update(role='retrieval_reference',documented_expectation=False,
                      provider_role=(observed or {}).get('provider_role'))
        if (channel != 'minutes' or not observed or observed.get('raw_reparsed') is not True
                or pd.notna(published) or pd.isna(retrieved) or not as_of-pd.Timedelta(minutes=45)<=retrieved<=as_of
                or capture.get('url') != row['source'] or observed.get('current_sha256') != capture.get('sha256')
                or definition['conditional_on_playing'] or not 0 < value <= 48
                or ('feed','daily') in forecast_lineage_keys(row,family)):
            reason = 'Invalid retrieval-only reference'
        elif pd.notna(news):
            witness = (observed or {}).get('post_news_workload') or {}
            witness_clock, witness_seen = publication_times(pd.Series([
                witness.get('published_at'), witness.get('retrieved_at')]))
            if (witness.get('raw_reparsed') is True and witness.get('role') == 'corroboration_only'
                    and witness.get('statistic') == 'overall_minutes_median'
                    and witness.get('family') != family
                    and pd.notna(witness_clock) and pd.notna(witness_seen)
                    and news <= witness_clock <= witness_seen <= as_of and news <= retrieved
                    and .95 <= _number(witness.get('play_probability')) <= 1
                    and abs(_number(witness.get('value')) - value) <= 2
                    and not forecast_lineage_keys(row, family).intersection(forecast_lineage_keys(witness))):
                reason = 'Eligible retrieval-only workload reference, dated post-news corroboration; not independent vote'
                report['post_news_workload'] = witness
            else:
                reason = 'Unknown update time after material player/team news; needs independent current workload'
        else:
            reason = 'Eligible retrieval-only workload reference, not independent vote'
        return dict(report, reason=reason)
    if supplied_capture is not None and (not isinstance(supplied_capture, dict)
            or capture.get('url') != expected_url
            or not re.fullmatch(r'[a-fA-F0-9]{64}', str(capture.get('sha256', '')))):
        reason = 'Malformed source capture'
    elif capture.get('slate_date') not in (None, as_of.date().isoformat()):
        reason = 'Capture is for a different slate'
    elif captured_publication is not None and (not reviewed or captured_publication != '') and (pd.isna(captured_clock)
            or explicit_publication is not None and direct_clock != captured_clock):
        reason = 'Contradictory publisher clocks'
    elif (observed is None and (pd.isna(published) or pd.isna(retrieved) or not published <= retrieved <= as_of
          or pd.notna(capture_time) and not published <= capture_time <= as_of)):
        reason = 'Missing or incompatible publication and retrieval times'
    elif not age_review and observed is None and published < as_of - pd.Timedelta(hours=6):
        reason = 'Stale publication'
    elif pd.notna(news) and (pd.isna(freshness_bound) or freshness_bound < news):
        reason = 'Predates reviewed player or team change'
    elif ('feed', 'daily') in forecast_lineage_keys(report, family):
        reason = 'Forecast shares the DAILY baseline lineage'
    elif (definition['conditional_on_playing']
          or _tag(row.get('evidence_status')) in {'unreliable', 'incompatible', 'rejected', 'conflicted'}
          or row.get('reliable') is False or basis not in UNKNOWN | {'unconditional'}):
        reason = 'Explicitly conditional, unreliable or incompatible evidence'
    elif channel == 'points' and not (expectation or witness or comparable) and statistic not in UNKNOWN:
        reason = 'Non-mean statistic is incompatible with a direct FD adjustment'
    elif channel == 'minutes' and statistic not in EXPECTATION | UNKNOWN | {'overall_median'}:
        reason = 'Incompatible workload statistic'
    elif (row.get('official') is True or report['value'] is None
          or not 0 < value <= (150 if channel == 'points' else 48)):
        reason = 'Outside supported numerical range'
    elif _tag(row.get('status')) in UNCERTAIN or (row.get('play_probability') is not None
                                                  and not 0.90 <= probability <= 1):
        reason = 'Source indicates availability risk'
    elif observed is None and published < as_of - pd.Timedelta(hours=6):
        reason = 'Stale publication'
        if capture.get('slate_date') == as_of.date().isoformat() and (verified or comparable or witness):
            report['same_slate_freshness_reviewable'] = True
    elif comparable:
        reason = 'Eligible published projection for explicit consensus review'
    elif witness:
        reason = 'Eligible high-participation median for corroboration only'
    else:
        reason = 'Eligible vote' if verified else 'Eligible conservative reference with limited documentation'
    return dict(report, reason=reason)


def _recheck_freshness(observations, plan, as_of, latest_event):
    chosen = plan.get('freshness')
    if not isinstance(chosen, dict):
        return
    for metric, votes in observations.items():
        review = chosen.get(metric)
        if not isinstance(review, dict):
            continue
        originals = [vote for vote in votes if vote['capture_sha256'] == review.get('forecast_id')]
        witnesses = [vote for records in observations.values() for vote in records
                     if vote['capture_sha256'] == review.get('witness_id') and vote['reason'].startswith('Eligible')
                     and vote.get('published_at') and (vote.get('documented_expectation')
                                                       or vote['role'] == 'corroboration_only')]
        if len(originals) != 1 or not originals[0].get('same_slate_freshness_reviewable') or not witnesses:
            continue
        target = originals[0]
        witness = witnesses[0]
        if forecast_lineage_keys(target, target['family']) & forecast_lineage_keys(witness, witness['family']):
            continue
        trace = event_freshness(review, forecast_id=target['capture_sha256'], witness_id=witness['capture_sha256'],
                                forecast_clock=pd.Timestamp(target['published_at']),
                                witness_clock=pd.Timestamp(witness['published_at']), cutoff=as_of,
                                latest_event=latest_event if pd.notna(latest_event) else None)
        if trace:
            target.update(event_aware_freshness=trace,
                          reason='Eligible reviewed same-slate forecast with independent current corroboration')


def agreement_band(spread):
    """Keep (2, 3) and (4, 5) in the stricter adjacent review bands."""
    if spread <= 2 + 1e-9:
        return 'strong'
    return 'decent_review' if spread <= 4 + 1e-9 else 'deeper_scrutiny'


def _independent_review(votes, *, require_disagreement=True):
    if not all((row['documented_expectation'] or row.get('reviewed_published_projection')) and
               row['role'] == 'estimate' for row in votes):
        return False
    reviews = [row.get('review') or {} for row in votes]
    hashes = {row['capture_sha256'] for row in votes}
    if None in hashes or len(hashes) != len(votes):
        return False
    trails = [review.get('projection_lineages') for review in reviews]
    if not all(isinstance(trail, list) and trail for trail in trails):
        return False
    if any(upstream_key(name) in {'', 'unknown', 'unverified', 'daily'} for trail in trails for name in trail):
        return False
    required = ('reviewer', 'role_and_availability_evidence',
                'permitted_access_evidence', 'basis_evidence', 'lineage_evidence')
    if require_disagreement:
        required += ('disagreement_evidence',)
    return all(all(str(review.get(key) or '').strip() for key in required) for review in reviews)


def _documented_resolution(votes):
    """Bind proposed exceptions to the original independently reviewed records."""
    if not _independent_review(votes):
        return None
    choices = {row['review'].get('agreement_decision') for row in votes}
    if len(choices) == 1 and choices <= {'review_disagreement', 'review_deeper_disagreement', 'supersede_daily'}:
        return choices.pop()
    return None


def _point_semantics(rows):
    return {('published_projection' if row.get('reviewed_published_projection') else 'expectation') for row in rows}


def _vote_signature(row):
    return row['value'], row['role'], bool(row.get('reviewed_published_projection'))


def _independent_votes(rows):
    by_family = defaultdict(list)
    for row in rows:
        by_family[upstream_key(row['family'])].append(row)
    votes = []
    for rows in by_family.values():
        def clock(row):
            return row['published_at'] or (row['retrieved_at'] if row.get('observed_freshness') else None)

        latest = max((clock(row) for row in rows if clock(row)), default=None)
        current = [row for row in rows if clock(row) == latest]
        eligible = [row for row in current if row['reason'].startswith('Eligible')]
        # An incompatible or conflicting latest snapshot cannot revive an older vote.
        typed = [row for row in eligible if row['documented_expectation'] or row.get('reviewed_published_projection')]
        if (len(eligible) != len(current) or len({(row['value'], row['role']) for row in eligible}) != 1
                or len(_point_semantics(typed)) > 1):
            if eligible:
                return [], 'Conflicting latest evidence from one source family'
            continue
        votes.append(min(eligible, key=lambda row: (not bool(row.get('review')), row['documented_expectation'])))
    targets, conflict = deduplicate_forecasts([row for row in votes if row['role'] == 'estimate'],
                                             signature=_vote_signature)
    if conflict:
        return [], 'Conflicting forecasts share an upstream source or original capture'
    if len(targets) >= 2:
        return targets, ''
    target_keys = set().union(*(forecast_lineage_keys(row, row['family']) for row in targets))
    witnesses, conflict = deduplicate_forecasts([
        row for row in votes if row['role'] == 'corroboration_only'
        and not target_keys.intersection(forecast_lineage_keys(row, row['family']))
    ], signature=_vote_signature)
    if conflict:
        return [], 'Conflicting corroboration shares an upstream source or original capture'
    return targets + witnesses, ''


def _review(rows, baseline, max_gap, *, opt_in=False, channel=None, player=None, candidate=None, workload=()):
    rows = [row for row in rows if (row.get('review') or {}).get('agreement_decision') != GAP_ROLE_REVIEW]
    if candidate is not None and channel == 'minutes':
        rows = [dict(row, role='corroboration_only')
                if row.get('statistic') == 'overall_median' and row['reason'].startswith('Eligible')
                else row for row in rows]
    retrieval = [row for row in rows if row['role']=='retrieval_reference']
    votes, problem = _independent_votes([row for row in rows if row['role']!='retrieval_reference'])
    if problem:
        return None, problem
    group_trace = None
    if candidate is not None and channel == 'points':
        votes, group_trace = _candidate_group(votes, candidate)
        if group_trace and group_trace['disposition'] == 'hold':
            return None, group_trace['reason']
    targets = [row for row in votes if row['role'] == 'estimate']
    role = (candidate or {}).get('bounded')
    directional = directional_review(votes, baseline) if candidate and channel == 'points' else None
    references = [row for row in votes if row['role']=='corroboration_only']
    signed_direction = (len(targets) == 1 and references and directional is not None
                        and operator_review(role, ('role_evidence', 'directional_evidence', 'disagreement_evidence'))
                        and exact_records(role.get('directional_witness_ids'), [r['capture_sha256'] for r in references]))
    # Explicit candidate-only review. A real source plus native role/history
    # support is not a second forecast. The old weights remain trial constants.
    bounded_options = len(targets) == 1 and (len(votes) == 1 or signed_direction or candidate is not None and all(
        row['role'] == 'corroboration_only' and abs(row['value'] - targets[0]['value']) <= 2
        for row in votes if row is not targets[0]))
    if opt_in and bounded_options and player is not None and (candidate is None or channel == 'points'):
        target=targets[0]; review=target.get('review') or {}
        history=_number(player.get('history_games'))
        current_role = player.get('prelock_starter')
        role_supported=(isfinite(history) and history>=3 or current_role=='starter'
                        or candidate is not None and current_role=='bench')
        if (review.get('agreement_decision')=='bounded_role_review' and role_supported
                and _independent_review(targets, require_disagreement=False)
                and all(str(review.get(k) or '').strip() for k in ('workload_evidence','daily_conflict_evidence'))):
            if candidate is not None:
                witness = [v for v in workload if v.get('gap_review_reparsed') and v['documented_expectation']
                           and v['reason'].startswith('Eligible') and v['capture_sha256'] != target['capture_sha256']
                           and not forecast_lineage_keys(v, v['family']) & forecast_lineage_keys(target, target['family'])
                           and (not signed_direction or all(not forecast_lineage_keys(v, v['family']) &
                               forecast_lineage_keys(ref, ref['family']) for ref in references))
                           and operator_review(role, ('role_evidence',))
                           and role.get('forecast_id') == target['capture_sha256']
                           and role.get('workload_id') == v['capture_sha256']]
                if not target.get('gap_review_reparsed') or len(witness) != 1:
                    return None, 'Bounded use requires an independent exact dated workload capture'
            weight=REASONABLE if target['documented_expectation'] else UNDOCUMENTED
            return dict(estimate=target['value'],weight=weight,spread=0.,votes=targets,
                        method='bounded_role_review',review_band='role_supported_single_source',
                        **({'directional_review': directional} if signed_direction else {}),
                        **({'workload_witness': witness[0]} if candidate is not None else {})), ''
    if not targets or len(votes) < 2:
        if opt_in and channel == 'minutes' and player is not None and retrieval:
            valid = [row for row in retrieval if row['reason'].startswith('Eligible retrieval-only')]
            refs, conflict = deduplicate_forecasts(valid, signature=_vote_signature)
            history, recent = _number(player.get('history_games')), _number(player.get('recent_mpg'))
            confirmed = player.get('prelock_starter')
            if (not conflict and len(refs)==1 and isfinite(history) and history>=3 and isfinite(recent)
                    and abs(refs[0]['value']-recent)<=4
                    and (confirmed not in {'starter','bench'} or confirmed==refs[0]['provider_role'])
                    and all(abs(row['value']-refs[0]['value'])<=4 for row in targets)):
                return dict(estimate=refs[0]['value'],weight=UNDOCUMENTED,spread=0.,votes=refs,
                            method='retrieval_role_review',review_band='retrieval_only_history_supported'), ''
        return None, 'Fewer than two fresh eligible source families' 
    values = [row['value'] for row in votes]
    spread = max(values) - min(values)
    band = agreement_band(spread)
    resolution = _documented_resolution(votes)
    native_median = (opt_in and channel == 'minutes' and band == 'decent_review'
                     and all(row.get('review', {}).get('agreement_decision') == 'native_minutes_median'
                             and row['documented_expectation'] for row in votes))
    accepted_disagreement = resolution == ('review_deeper_disagreement' if band == 'deeper_scrutiny'
                                           else 'review_disagreement')
    spread_review_required = (spread > 3 + 1e-9 or candidate is not None and band != 'strong'
                              and all(v['documented_expectation'] or v.get('reviewed_published_projection') for v in votes))
    if spread_review_required and not native_median and not accepted_disagreement:
        if opt_in:
            detail = ('Decent agreement requires documented reconciliation before scoring'
                      if band == 'decent_review' else 'Source disagreement requires deeper review')
            return None, f'{detail} ({spread:.3g} spread)'
        return None, 'Source spread exceeds three and requires review'
    estimate = float(median(row['value'] for row in targets))
    material = abs(estimate - baseline) >= max_gap
    # Source spread and disagreement with DAILY are distinct decisions.
    # The existing strong-consensus action remains an explicit legacy pair.
    daily_conflict_reviewed = all(str((row.get('review') or {}).get('daily_conflict_evidence') or '').strip()
                                  for row in votes)
    reviewed_replacement = (resolution == 'supersede_daily' and band == 'strong'
                            or material and band != 'strong' and accepted_disagreement and daily_conflict_reviewed)
    published_projection = any(row.get('reviewed_published_projection') for row in votes)
    if published_projection and len(_point_semantics(targets)) > 1:
        return None, 'Published projections and expected means need separate consensus'
    if published_projection and not reviewed_replacement:
        return None, 'Published projections require documented source agreement and a separate DAILY decision'
    if material and not reviewed_replacement:
        return None, 'Consensus differs materially from DAILY and requires review'
    if reviewed_replacement:
        return dict(estimate=estimate, weight=1.0, spread=spread, votes=votes,
                    method='reviewed_consensus', review_band=band,
                    published_projection=published_projection, daily_conflict_reviewed=daily_conflict_reviewed,
                    **({'group_reconciliation': group_trace} if group_trace else {})), ''
    if native_median:
        workload = independent_workload_median(values)
        if workload is None:
            return None, 'Reviewed workload exceeds the native independent minutes spread'
        return dict(estimate=workload, weight=None, spread=spread, votes=votes,
                    method='native_minutes_median', review_band=band), ''
    weight = STRONG if spread <= 2 + 1e-9 else REASONABLE
    if not all(row['documented_expectation'] for row in votes):
        weight = min(weight, UNDOCUMENTED)
    return dict(estimate=estimate, weight=weight, spread=spread, votes=votes,
                **({'review_band': band} if opt_in else {}),
                **({'group_reconciliation': group_trace} if group_trace else {})), ''


def directional_review(rows, baseline):
    """Triage independent same-side observations without voting across definitions."""
    baseline = _number(baseline)
    votes, problem = _independent_votes(rows)
    if problem or not isfinite(baseline) or baseline <= 0 or len(votes) < 2:
        return None
    deltas = [row['value'] - baseline for row in votes]
    if not all(delta > 0 for delta in deltas) and not all(delta < 0 for delta in deltas):
        return None
    spread = max(deltas) - min(deltas)
    estimates = [row['value'] for row in votes if row['role']=='estimate']
    return dict(direction='above' if deltas[0] > 0 else 'below', daily=baseline,
                observed_spread=spread, review_band=agreement_band(spread),
                estimate_spread=max(estimates)-min(estimates) if len(estimates)>1 else None,
                records=[{k: row.get(k) for k in ('source', 'family', 'capture_sha256', 'role', 'statistic',
                          'basis', 'value', 'published_at', 'retrieved_at')} | {'delta_from_daily': delta}
                         for row,delta in zip(votes,deltas,strict=True)])


def _candidate_group(votes, candidate):
    if len({bool(v.get('reviewed_published_projection')) for v in votes if v['role']=='estimate'}) <= 1:
        return votes, None
    return compatible_group(
        votes, candidate.get('group'), record_id=lambda v: v['capture_sha256'], value=lambda v: v['value'],
        basis=lambda v: ('corroboration' if v['role'] != 'estimate' else
                         'published' if v.get('reviewed_published_projection') else
                         'expected' if v['documented_expectation'] else 'unclassified'),
        family=lambda v: v['family'])


def review_missing_points(rows, *, candidate=None):
    """Qualify exact reviewed point votes before checking missing-baseline workload."""
    votes, problem = _independent_votes([row for row in rows if row['role']!='retrieval_reference'])
    if problem:
        return None, problem
    group_trace = None
    if candidate is not None:
        votes, group_trace = _candidate_group(votes, candidate)
        if group_trace and group_trace['disposition'] == 'hold':
            return None, group_trace['reason']
    # One explicitly reviewed compatible forecast is not two point votes.
    # The missing-baseline applicator separately validates availability and workload.
    targets = [row for row in votes if row['role'] == 'estimate']
    if len(targets) == 1 and (targets[0].get('review') or {}).get('agreement_decision') == GAP_ROLE_REVIEW:
        target = targets[0]
        if (target.get('gap_review_reparsed') is not True or not _independent_review(targets, require_disagreement=False)
                or not str(target['review'].get('workload_evidence') or '').strip()):
            return None, 'Single-source missing DAILY requires exact reviewed original forecast and workload'
        if any(abs(row['value'] - target['value']) > 4 for row in votes if row['role'] == 'corroboration_only'):
            return None, 'Single-source missing DAILY has conflicting point corroboration'
        return dict(estimate=target['value'], spread=0., votes=targets, review_band='single_forecast_workload_review',
                    published_projection=bool(target.get('reviewed_published_projection')), gap_role_review=True), ''
    if (len(votes) < 2 or not _independent_review(votes, require_disagreement=False)
            or any(row['review'].get('agreement_decision') != 'recover_missing_daily' for row in votes)):
        return None, 'Missing DAILY needs two independent documented recovery records'
    if len(_point_semantics(votes)) != 1:
        return None, 'Published projections and expected means need separate consensus'
    values = [row['value'] for row in votes]
    spread = max(values) - min(values)
    band = agreement_band(spread)
    if band != 'strong':
        expected = 'review_disagreement' if band == 'decent_review' else 'review_deeper_disagreement'
        if not all(row['review'].get('source_disagreement_decision') == expected and
                   str(row['review'].get('disagreement_evidence') or '').strip() for row in votes):
            return None, 'Missing DAILY point disagreement requires an explicit source-spread review'
    return dict(estimate=float(median(values)), spread=spread, votes=votes, review_band=band,
                published_projection=bool(votes[0].get('reviewed_published_projection')),
                **({'group_reconciliation': group_trace} if group_trace else {})), ''


def review_missing_workload(rows, *, gap_role_review=False):
    """Retain only current, independent, reviewed expected-minute observations."""
    rows = [row for row in rows if ((row.get('review') or {}).get('agreement_decision') == GAP_ROLE_REVIEW) == gap_role_review]
    if gap_role_review:
        rows = [row for row in rows if row.get('gap_review_reparsed') is True and
                str((row.get('review') or {}).get('workload_evidence') or '').strip()]
    votes, problem = _independent_votes([row for row in rows if row['role']!='retrieval_reference'])
    if problem:
        return [], problem
    supported = [row for row in votes if row['documented_expectation'] and
                 _independent_review([row], require_disagreement=False)]
    return supported, '' if supported else 'Missing DAILY needs current documented workload'


def _joint_review(player, choices, review, as_of, observations=None):
    """Join authorized expected workload and production with official role-rate evidence."""
    from nba_missing_baseline import _history

    points, minutes = choices.get('points'), choices.get('minutes')
    if (not operator_review(review, ('role_evidence', 'production_evidence'))
            or not points or not minutes or points.get('published_projection')
            or points.get('method') != 'reviewed_consensus'
            or minutes.get('method') not in {'reviewed_consensus', 'native_minutes_median'}
            or not all(v.get('documented_expectation') for item in (points, minutes) for v in item['votes'])
            or not exact_records(review.get('point_ids'), [v['capture_sha256'] for v in points['votes']])
            or not exact_records(review.get('minute_ids'), [v['capture_sha256'] for v in minutes['votes']])
            or player.prelock_starter not in {'starter', 'bench'}):
        return None
    samples = _history(player.get('fallback_rate_history_json'), as_of, player.prelock_starter)
    if (supported_rate(samples, points['estimate'], minutes['estimate'])
            and review.get('official_game_ids') == [row['game_id'] for row in samples]):
        proof = dict(rate_samples=samples)
    else:
        witness = _joint_rate_witness(observations or {}, points, minutes, review.get('rate_witness'))
        if not witness:
            return None
        proof = dict(rate_witness=witness)
    return dict(points=points['estimate'], minutes=minutes['estimate'],
                diagnostic_fd_per_minute=points['estimate']/minutes['estimate'],
                review=review, **proof)


def _joint_rate_witness(observations, points, minutes, witness):
    """Use a separate exact paired expected-score and workload reference as a feasibility check."""
    if not operator_review(witness, ('production_evidence',)) or not all(
            re.fullmatch(r'[a-f0-9]{64}', str(witness.get(metric + '_id', ''))) for metric in ('points', 'minutes')):
        return None
    used_lineages = {key for choice in (points, minutes) for vote in choice['votes']
                     for key in forecast_lineage_keys(vote, vote['family'])}
    selected = {}
    for metric, choice in (('points', points), ('minutes', minutes)):
        exact = [vote for vote in observations.get(metric, []) if vote.get('capture_sha256') == witness.get(metric + '_id')
                 and vote.get('documented_expectation') and vote['reason'].startswith('Eligible')
                 and abs(vote['value'] - choice['estimate']) <= 2
                 and not (forecast_lineage_keys(vote, vote['family']) & used_lineages)]
        if len(exact) != 1:
            return None
        selected[metric] = exact[0]
    if (selected['points']['family'] != selected['minutes']['family']
            or selected['points']['capture_sha256'] != selected['minutes']['capture_sha256']
            and (not selected['points'].get('published_at')
                 or selected['points']['published_at'] != selected['minutes'].get('published_at'))):
        return None
    return selected


def _review_positive_baseline(player, observations, max_point_gap, opt_in, plan):
    return {'points': _review(observations['points'], player.projected_fd_points, max_point_gap,
                              opt_in=opt_in, channel='points', player=player, candidate=plan,
                              workload=observations['minutes']),
            'minutes': _review(observations['minutes'], player.projected_minutes, 6,
                               opt_in=opt_in, channel='minutes', player=player, candidate=plan)}


def _review_joint_with_reference(player, observations, plan, max_point_gap, opt_in, as_of):
    """Separate a nominated reference only when the complete joint decision qualifies."""
    decision = plan.get('joint') if plan else None
    witness = decision.get('rate_witness') if isinstance(decision, dict) else None
    if not operator_review(witness, ('production_evidence',)):
        return None, None
    voting = {metric: [row for row in observations[metric]
                       if row.get('capture_sha256') != witness.get(metric + '_id')]
              for metric in ('points', 'minutes')}
    reviewed = _review_positive_baseline(player, voting, max_point_gap, opt_in, plan)
    choices = {metric: review for metric, (review, _) in reviewed.items() if review is not None}
    joint = _joint_review(player, choices, decision, as_of, observations)
    if not joint or 'rate_witness' not in joint:
        return None, None
    return reviewed, joint


def apply_numerical_agreement(scored, evidence, projections, as_of, cutoff, *, families, max_point_gap,
                              reviewed_inputs=None, admission_policy=None):
    """Select one adjustment lane and preserve strict outputs and the evidence trail."""
    as_of = pd.Timestamp(as_of)
    plans = load_policy(admission_policy)
    checked = {'points': defaultdict(list), 'minutes': defaultdict(list)}
    review_audit = defaultdict(list)
    reparsed = {}
    if plans is not None and reviewed_inputs is not None:
        notes, points, _ = reviewed_inputs
        for channel, rows in [('points', points), ('minutes', notes)]:
            for row in rows:
                capture = row.get('numerical_capture') or {}
                key = (channel, row['fanduel_id'], row['source'], capture.get('sha256'), row.get('retrieved_at'))
                reparsed[key] = row
    for channel, rows in [('points', projections), ('minutes', evidence)]:
        for row in rows:
            family = families[channel].get(row.get('source'))
            registered_family = (isinstance(row.get('reviewed_capture') or row.get('numerical_capture'), dict)
                                 and isinstance(row.get('registered_review'), dict)
                                 and row.get('registered_review_family'))
            if registered_family:
                from nba_registered_provider import family_for_provider_url

                if family_for_provider_url(row.get('source')) != registered_family:
                    continue
                family = registered_family
                capture = row.get('numerical_capture') or row.get('reviewed_capture')
                exact = reparsed.get((channel, row['fanduel_id'], row['source'],
                                      capture.get('sha256'), row.get('retrieved_at')))
                if (exact is not None and exact[channel] == row.get(channel)
                        and exact['registered_review'] == row['registered_review']):
                    continue
            if family is None or row.get(channel) is None:
                continue
            pid = row['fanduel_id']
            checked[channel][pid].append(_vote(row, channel, family, as_of, cutoff.get(pid),
                                               reviewed=bool(registered_family),
                                               age_review=bool((plans or {}).get(pid, {}).get('freshness'))))
    if reviewed_inputs is not None:
        notes, points, audit = reviewed_inputs
        for channel, rows in [('points', points), ('minutes', notes)]:
            for row in rows:
                pid = row['fanduel_id']
                checked[channel][pid].append(_vote(row, channel, row['registered_review_family'],
                                                    as_of, cutoff.get(pid), reviewed=True, gap_reparsed=True,
                                                    age_review=bool((plans or {}).get(pid, {}).get('freshness'))))
        for row in audit:
            review_audit[row.get('fanduel_id')].append(row)

    result = scored.copy()
    result['agreement_strict_fd_points'] = result.adjusted_fd_points
    result['agreement_strict_minutes'] = result.adjusted_minutes
    result['agreement_channel'] = ''
    result['agreement_reason'] = ''
    result['agreement_weight'] = 0.0
    result['agreement_evidence_json'] = '[]'
    eligible_baseline = usable_daily(result)
    opt_in = reviewed_inputs is not None
    if plans is not None and set(plans) - set(result.fanduel_id):
        raise ValueError('Research admission review contains an unknown NBA player ID.')
    for i, player in result.iterrows():
        observations = {key: ledger.get(player.fanduel_id, []) for key, ledger in checked.items()}
        plan = plans.get(player.fanduel_id, {}) if plans is not None else None
        if plan and _tag(player.prelock_status) not in UNCERTAIN:
            _recheck_freshness(observations, plan, as_of, cutoff.get(player.fanduel_id))
        joint = None
        reviews = {}
        if eligible_baseline.at[i]:
            reviews, joint = _review_joint_with_reference(
                player, observations, plan, max_point_gap, opt_in, as_of)
            if reviews is None:
                reviews = _review_positive_baseline(player, observations, max_point_gap, opt_in, plan)
        if not eligible_baseline.at[i] and not player.fallback_projection_applied and observations['points']:
            reviews['points'] = review_missing_points(observations['points'], candidate=plan)
        eligible_choices = {key: item for key, (item, _) in reviews.items() if item is not None}
        if plan and joint is None:
            joint = _joint_review(player, eligible_choices, plan.get('joint'), as_of, observations)
        result.at[i, 'agreement_evidence_json'] = json.dumps(
            {'observations': observations, 'lanes': reviews,
             **({'joint_review': joint} if joint else {}),
             **({'reviewed_inputs': review_audit.get(player.fanduel_id, [])} if opt_in else {})},
            sort_keys=True)
        joint_preserves_reviewed_minutes = (joint is not None
            and player.minutes_method == 'prelock_independent_consensus'
            and abs(joint['minutes'] - player.adjusted_minutes) < 1e-9)
        if not bool(player.eligible) or _tag(player.prelock_status) in UNCERTAIN or (_tag(player.prelock_status) != 'available' and _tag(player.injury_flag) in UNCERTAIN):
            reason = 'Availability or eligibility hold'
        elif not eligible_baseline.at[i]:
            chosen, reason = reviews.get('points', (None, 'No usable DAILY baseline'))
            if chosen is not None:
                if 'Conflicting official starter' in player.prelock_change:
                    reason = 'Conflicting current role evidence'
                else:
                    reason = apply_reviewed_missing_baseline(result, i, chosen, observations, as_of, cutoff)
                    if result.at[i, 'fallback_projection_applied']:
                        result.at[i, 'agreement_channel'] = 'points'
                        result.at[i, 'agreement_weight'] = float('nan')
        elif (player.minutes_method not in {'DAILY_only_unverified', 'official_available_baseline'}
              and not joint_preserves_reviewed_minutes
              and not (player.minutes_method == 'provisional_corroborated_rotation'
                       and (joint or (reviews['minutes'][0] or {}).get('method') == 'native_minutes_median')
                       and 'Conflicting official starter' not in player.prelock_change)):
            reason = 'Existing minutes or status adjustment takes priority'
        else:
            choices = {channel: review for channel, (review, _) in reviews.items() if review is not None}
            if 'Conflicting official starter' in player.prelock_change:
                reason = 'Conflicting current role evidence'
            elif joint:
                result.at[i, 'adjusted_minutes'] = joint['minutes']
                result.at[i, 'adjusted_fd_points'] = joint['points']
                result.at[i, 'blended_fd_points'] = joint['points']
                result.at[i, 'agreement_channel'] = 'points'
                result.at[i, 'agreement_weight'] = 1.0
                if not joint_preserves_reviewed_minutes:
                    result.at[i, 'minutes_method'] = 'experimental_minutes_agreement'
                result.at[i, 'projection_warning'] = ''
                result.at[i, 'projection_method'] = 'Joint reviewed expected production and workload'
                result.at[i, 'blend_status'] = 'Reviewed points and minutes applied'
                reason = ('Exact expected production and minutes supported by a separate paired rate reference'
                          if 'rate_witness' in joint else
                          'Exact expected production and minutes supported by official role-rate history')
            elif {'points', 'minutes'} <= set(choices) and (
                    (choices['points']['estimate'] - player.projected_fd_points)
                    * (choices['minutes']['estimate'] - player.projected_minutes) < 0):
                reason = 'Point and minute lanes imply opposing adjustments and require review'
            elif not choices:
                reason = ' | '.join(f'{channel}: {note}' for channel, (_, note) in reviews.items())
            else:
                channel = max(choices, key=lambda key: (
                    choices[key].get('method') == 'native_minutes_median', choices[key]['weight'] or 0, key == 'minutes'))
                chosen = choices[channel]
                estimate, weight = chosen['estimate'], chosen['weight']
                if chosen.get('method') == 'reviewed_consensus':
                    if channel == 'minutes':
                        result.at[i, 'adjusted_minutes'] = estimate
                        result.at[i, 'minutes_method'] = 'experimental_minutes_agreement'
                    points = player.fppm * estimate if channel == 'minutes' else estimate
                    result.at[i, 'adjusted_fd_points'] = points
                    result.at[i, 'blended_fd_points'] = points if channel == 'points' else float('nan')
                    if channel == 'minutes':
                        method = 'Reviewed independent minutes median'
                    else:
                        method = ('Reviewed consensus of published FD projections' if chosen['published_projection']
                                  else 'Reviewed consensus of expected FD points')
                    result.at[i, 'projection_method'] = method
                    result.at[i, 'blend_status'] = f'Reviewed {channel} consensus supersedes DAILY'
                    result.at[i, 'agreement_channel'] = channel
                    result.at[i, 'agreement_weight'] = weight
                    tier = {'strong': 'Strong independent consensus', 'decent_review': 'Reviewed moderate independent spread',
                            'deeper_scrutiny': 'Reviewed deeper independent disagreement'}[chosen['review_band']]
                    result.at[i, 'agreement_reason'] = f'{tier} and a documented DAILY conflict'
                    continue
                if chosen.get('method') == 'native_minutes_median':
                    result.at[i, 'adjusted_minutes'] = estimate
                    result.at[i, 'adjusted_fd_points'] = player.fppm * estimate
                    result.at[i, 'minutes_method'] = 'prelock_independent_consensus'
                    result.at[i, 'confidence'] = 'medium'
                    result.at[i, 'projection_method'] = 'Reviewed native independent minutes median'
                    result.at[i, 'blend_status'] = 'Reviewed minutes agreement applied'
                    result.at[i, 'blended_fd_points'] = float('nan')
                    result.at[i, 'agreement_channel'] = channel
                    result.at[i, 'agreement_weight'] = float('nan')
                    result.at[i, 'agreement_reason'] = 'Decent agreement applied with documented native minutes review'
                    if player.minutes_method == 'provisional_corroborated_rotation':
                        result.at[i, 'projection_warning'] = ''
                    continue
                if channel == 'minutes':
                    minutes = (1 - weight) * player.projected_minutes + weight * estimate
                    points = player.fppm * minutes
                    result.at[i, 'adjusted_minutes'] = minutes
                    result.at[i, 'minutes_method'] = 'experimental_minutes_agreement'
                else:
                    points = (1 - weight) * player.projected_fd_points + weight * estimate
                result.at[i, 'adjusted_fd_points'] = points
                result.at[i, 'blended_fd_points'] = points if channel == 'points' else float('nan')
                result.at[i, 'blend_status'] = f'Experimental {channel} agreement applied'
                result.at[i, 'projection_method'] = f'{1 - weight:.0%} DAILY / {weight:.0%} experimental {channel} agreement'
                result.at[i, 'agreement_channel'] = channel
                result.at[i, 'agreement_weight'] = weight
                tier = 'Strong' if chosen['spread'] <= 2 + 1e-9 else 'Reasonable'
                reason = f'{tier} agreement from {len(chosen["votes"])} families at {weight:.0%} weight'
                if chosen.get('method') == 'bounded_role_review':
                    reason = f'Candidate bounded role review: one forecast at {weight:.0%}; native role/history present, separate workload and DAILY conflict reviewed'
                if chosen.get('method') == 'retrieval_role_review':
                    reason = ('Candidate retrieval-only workload reference at 10%; publication unknown, native recent minutes corroborate, ' +
                              ('dated post-news workload corroborates' if chosen['votes'][0].get('post_news_workload')
                               else 'no known material change') + '; not an independent vote')
                if weight == UNDOCUMENTED:
                    reason += ' with a documentation cap'
                if any(vote['role'] == 'corroboration_only' for vote in chosen['votes']):
                    reason += ('. Minutes median used only to corroborate' if plan is not None and channel == 'minutes'
                               else '. High-participation median used only to corroborate')
        result.at[i, 'agreement_reason'] = reason
    return result
