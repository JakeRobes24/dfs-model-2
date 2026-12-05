"""Validate a frozen lineup receipt against externally recorded pre-lock digests.

This verifies content and chronology against supplied evidence, not its authenticity.
A hash generated after lock or a matching total is not independent pre-lock proof.
No forecasts or selection changes are made.
"""
import csv
import hashlib
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation

SLOTS = {
    'NBA': ('PG', 'SG', 'SF', 'PF', 'C', 'G/F', 'F/C', 'UTIL', 'UTIL'),
    'NFL_MAIN': ('QB', 'RB1', 'RB2', 'WR1', 'WR2', 'WR3', 'TE', 'FLEX', 'DEF'),
    'NFL_SINGLE': ('MVP', 'FLEX', 'FLEX', 'FLEX', 'FLEX', 'FLEX'),
}


def stamp(s):
    if not isinstance(s, str):
        raise ValueError('Timestamp required')
    t = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError('Timestamp requires timezone')
    return t


def rows(raw, required):
    if not isinstance(raw, bytes):
        raise ValueError('Original bytes required')
    r = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if not r.fieldnames or len(r.fieldnames) != len(set(r.fieldnames)) or not set(required) <= set(r.fieldnames):
        raise ValueError('Missing or ambiguous CSV columns')
    result = list(r)
    if not result:
        raise ValueError('Empty receipt data')
    return result


def number(value):
    try:
        x = Decimal(value)
    except (InvalidOperation, TypeError):
        raise ValueError('Invalid numeric receipt field') from None
    if not x.is_finite():
        raise ValueError('Nonfinite receipt field')
    return x


def audit_lock_receipt(pool_bytes, entry_bytes, *, contest_id, format_name, expected_ids,
                       recorded_at, cutoff, evidence):
    """Check exact normalized IDs, lineup sums, roster slots and both byte hashes.

    Required normalized pool columns: id, projection_fd, salary. Entry columns:
    lineup, slot, id, reported_total. Evidence must be an external independently
    preserved receipt with source/record ID, both SHA256s, and observation time.
    Caller must verify external provenance; return value is never a certification.
    Contest slot eligibility/status validation remains a separate required check.
    """
    if format_name not in SLOTS:
        raise ValueError('Unknown contest format')
    cutoff, capture = stamp(cutoff), stamp(recorded_at)
    if capture >= cutoff:
        raise ValueError('Capture must precede lock')
    pool = rows(pool_bytes, ('id', 'projection_fd', 'salary'))
    entries = rows(entry_bytes, ('lineup', 'slot', 'id', 'reported_total'))
    ids = [p['id'] for p in pool]
    expected = list(expected_ids)
    if len(ids) != len(set(ids)) or len(expected) != len(set(expected)) or set(ids) != set(expected) or not all(i.startswith(str(contest_id)+'-') for i in ids):
        raise ValueError('Pool must match exact contest IDs')
    by_id = {p['id']: p for p in pool}
    groups = {}
    for r in entries:
        if not r['lineup'].strip() or r['id'] not in by_id:
            raise ValueError('Invalid lineup ID or player')
        groups.setdefault(r['lineup'], []).append(r)
    summaries = []
    for label, group in groups.items():
        if sorted(r['slot'] for r in group) != sorted(SLOTS[format_name]) or len({r['id'] for r in group}) != len(group):
            raise ValueError('Invalid roster slots or duplicate players')
        vals = {number(r['reported_total']) for r in group}
        if len(vals) != 1:
            raise ValueError('Inconsistent reported lineup totals')
        score = Decimal(0); salary = Decimal(0)
        for r in group:
            p = by_id[r['id']]; multiplier = Decimal('1.5') if r['slot']=='MVP' else Decimal(1)
            score += number(p['projection_fd'])*multiplier
            cost = number(p['salary'])
            if cost <= 0 or cost != cost.to_integral_value():
                raise ValueError('Invalid base salary')
            salary += cost*multiplier
        if salary > 60000:
            raise ValueError('Salary exceeds cap')
        reported = vals.pop()
        summaries.append(dict(lineup=label, calculated=str(score), reported=str(reported),
                              delta=str(reported-score), within_rounding=abs(reported-score)<=Decimal('0.005'), salary=str(salary)))
    hashes = {k:hashlib.sha256(v).hexdigest() for k,v in [('pool_sha256',pool_bytes),('entries_sha256',entry_bytes)]}
    external = False
    if evidence is not None:
        if not all(isinstance(evidence.get(k),str) and evidence[k].strip() for k in ('source','record_id')):
            raise ValueError('External evidence provenance required')
        if not capture <= stamp(evidence.get('observed_at')) < cutoff:
            raise ValueError('External evidence must be contemporaneous')
        if any(evidence.get(k)!=v for k,v in hashes.items()):
            raise ValueError('Receipt hash mismatch')
        external = True
    return dict(hashes=hashes, lineups=summaries, external_digest_matches=external,
                arithmetic_matches=all(s['within_rounding'] for s in summaries),
                certified=False, warning='External provenance and contest eligibility require independent review.')
