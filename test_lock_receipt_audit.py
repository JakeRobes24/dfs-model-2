import hashlib
import pytest
from lock_receipt_audit import audit_lock_receipt

POOL=b'id,projection_fd,salary\n1-1,10,8000\n1-2,10,8000\n1-3,10,8000\n1-4,10,8000\n1-5,10,8000\n1-6,10,8000\n'
ENTRY=b'lineup,slot,id,reported_total\na,MVP,1-1,65\na,FLEX,1-2,65\na,FLEX,1-3,65\na,FLEX,1-4,65\na,FLEX,1-5,65\na,FLEX,1-6,65\n'
KW=dict(contest_id='1',format_name='NFL_SINGLE',expected_ids=[f'1-{i}' for i in range(1,7)],recorded_at='2026-11-29T23:00:00Z',cutoff='2026-11-30T01:20:00Z',evidence=None)

def run(pool=POOL,entry=ENTRY,**kw):
    return audit_lock_receipt(pool,entry,**dict(KW,**kw))

def evidence():
    return dict(source='external archive',record_id='1',observed_at='2026-11-29T23:01:00Z',pool_sha256=hashlib.sha256(POOL).hexdigest(),entries_sha256=hashlib.sha256(ENTRY).hexdigest())

def test_mvp_and_salary():
    r=run();assert r['arithmetic_matches'] and r['lineups'][0]['salary']=='52000.0' and not r['certified']

def test_matching_external_evidence_not_self_certification():
    r=run(evidence=evidence());assert r['external_digest_matches'] and not r['certified']

def test_changed_total_flagged():
    assert not run(entry=ENTRY.replace(b',65',b',65.1'))['arithmetic_matches']

def test_hash_mismatch_rejected():
    with pytest.raises(ValueError,match='hash mismatch'):run(entry=ENTRY.replace(b',65',b',65.1'),evidence=evidence())

def test_late_evidence_rejected():
    with pytest.raises(ValueError,match='contemporaneous'):run(evidence=dict(evidence(),observed_at='2026-11-30T01:21:00Z'))

def test_late_capture_rejected():
    with pytest.raises(ValueError,match='precede'):run(recorded_at=KW['cutoff'])

def test_duplicate_entry_rejected():
    with pytest.raises(ValueError,match='duplicate'):run(entry=ENTRY.replace(b'FLEX,1-6',b'FLEX,1-5'))

def test_incomplete_pool_rejected():
    with pytest.raises(ValueError,match='exact contest'):run(expected_ids=['1-1'])

def test_nan_rejected():
    with pytest.raises(ValueError,match='Nonfinite'):run(pool=POOL.replace(b'1-1,10',b'1-1,NaN'))
