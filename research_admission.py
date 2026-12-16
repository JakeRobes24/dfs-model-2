"""Explicit admission-only candidate policy shared by the NBA and NFL reviewers."""
from collections import defaultdict
from math import isfinite
import re
from statistics import median

from provider_identity import forecast_lineage_keys


VERSION = 'admission-v1'
ORDINARY_STRONG_SPREAD = 2


def documented(value):
    return isinstance(value, str) and bool(value.strip())


def operator_review(review, keys):
    return isinstance(review, dict) and all(documented(review.get(k)) for k in ('reviewer', 'reason', *keys))


def exact_records(supplied, expected):
    return (isinstance(supplied, list) and all(isinstance(key, str) and re.fullmatch(r'[a-f0-9]{64}', key)
                                               for key in supplied)
            and len(supplied) == len(set(supplied)) and set(supplied) == set(expected))


def load_policy(policy):
    """Unknown versions fail closed, including on replay from a frozen receipt."""
    if policy is None:
        return None
    if not isinstance(policy, dict) or policy.get('version') != VERSION or not isinstance(policy.get('reviews'), dict):
        raise ValueError('Unsupported research admission policy or malformed operator reviews.')
    for pid, value in policy['reviews'].items():
        if not re.fullmatch(r'\d+-\d+', pid) or not isinstance(value, dict) or set(value) - {'group', 'joint', 'bounded'}:
            raise ValueError('Research review requires an exact player ID and supported review action.')
    return policy['reviews']


def compatible_group(records, review, *, record_id, value, basis, family):
    """Separate comparable estimates and account for every reviewed reference."""
    groups = defaultdict(list)
    for row in records:
        groups[basis(row)].append(row)
    if len(groups) <= 1:
        return records, None
    details = {str(name): [record_id(row) for row in items] for name, items in groups.items()}
    hold = dict(disposition='hold', groups=details)
    if ('unclassified' in groups or not operator_review(review, ('comparability_evidence', 'role_evidence'))):
        return [], dict(hold, reason='Mixed definitions require an explicit comparable-group review')
    group = groups.get(review.get('basis'), [])
    others = [row for row in records if row not in group]
    if (len(group) < 2 or any(len(items) > 1 for name, items in groups.items() if name != review.get('basis'))
            or not exact_records(review.get('voting_ids'), [record_id(row) for row in group])
            or not exact_records(review.get('reference_ids'), [record_id(row) for row in others])):
        return [], dict(hold, reason='Competing groups or missing exact voting/reference bindings')
    lineages = [key for row in records for key in forecast_lineage_keys(row, family(row))]
    if len(lineages) != len(set(lineages)) or len(set(map(record_id, records))) != len(records):
        return [], dict(hold, reason='Shared source lineage across forecast definitions')
    estimate = median(map(value, group))
    if any(abs(value(row) - estimate) > ORDINARY_STRONG_SPREAD for row in others):
        return [], dict(hold, reason='Material cross-definition disagreement')
    return group, dict(disposition='reconciled', groups=details, voting=details[review['basis']],
                       nonvoting={record_id(row): 'Near the reviewed group; different statistic' for row in others})


def supported_rate(samples, points, minutes):
    """Use the already verified official sample range as a feasibility check."""
    rates = [row['fd'] / row['minutes'] for row in samples if row['minutes'] > 0
             and isfinite(row['fd']) and isfinite(row['minutes'])]
    return len(rates) >= 3 and minutes > 0 and min(rates) <= points/minutes <= max(rates)


def bind_policy(version, review, *, contest, daily, slate, cutoff):
    """Bind operator judgments to original exports and one decision time."""
    from hashlib import sha256

    if version != VERSION:
        raise ValueError('Unsupported research admission policy.')
    scope = dict(contest_sha256=sha256(contest).hexdigest(), daily_sha256=sha256(daily).hexdigest(),
                 slate_date=slate.isoformat(), cutoff=cutoff.isoformat())
    if review is None:
        return dict(version=version, reviews={})
    if not isinstance(review, dict) or any(review.get(k) != value for k, value in scope.items()):
        raise ValueError('Research admission review does not match original inputs, slate or cutoff.')
    load_policy(review)
    return dict(version=review['version'], reviews=review['reviews'])
