from datetime import date
import json
import numpy as np
import pandas as pd
import pytest
from nba_simulation import OutcomeDraws,candidate_range_receipt
from nba_simulation_evidence import draw_archive,recover_draw_archive,simulation_evidence,TRAINING_FIELDS


def fixture():
    ids=pd.Index([f'100-{n}' for n in range(10)])
    points=np.arange(40,dtype=float).reshape(4,10)+20
    out=OutcomeDraws(ids,np.full((4,10),25.),points)
    roster=pd.DataFrame({'lineup':['A']*9+['B']*9,'fanduel_id':list(ids[:9])+list(ids[1:])})
    pool=pd.DataFrame({'fanduel_id':ids,'adjusted_minutes':25.,'adjusted_fd_points':30.})
    ranges=out.lineup_ranges(roster).assign(reviewed_fd=270.)
    receipt=candidate_range_receipt(pool,roster,ranges,slate=date(2026,12,1),
               captured_at='2026-12-01T17:00:00Z',timing='before_scheduled_tip',
               draws=4,seed=42,training_players=30)
    return receipt,out


def test_roundtrip_preserves_exact_shared_draws_and_pairs():
    receipt,out=fixture()
    raw,pairs=draw_archive(receipt,out)
    recovered=recover_draw_archive(receipt,raw)
    assert recovered.fanduel_ids.equals(out.fanduel_ids)
    np.testing.assert_array_equal(recovered.minutes,out.minutes)
    np.testing.assert_array_equal(recovered.fd_points,out.fd_points)
    assert len(pairs)==1 and pairs.iloc[0].alternative_ahead_share==1


def test_changed_ranges_or_identity_do_not_validate():
    receipt,out=fixture()
    raw,_=draw_archive(receipt,out)
    changed=json.loads(receipt)
    changed['ranges'][0]['fd_p90']+=1
    with pytest.raises(ValueError,match='reproduce'):
        recover_draw_archive(json.dumps(changed),raw)
    out.fanduel_ids=pd.Index(['100-99',*list(out.fanduel_ids[1:])])
    with pytest.raises(ValueError,match='identities'):
        draw_archive(receipt,out)


def test_archive_rejects_unexpected_members():
    from io import BytesIO
    from zipfile import ZipFile
    receipt,_=fixture()
    raw=BytesIO()
    with ZipFile(raw,'w') as z:
        z.writestr('unrelated.npy',b'x')
    with pytest.raises(ValueError,match='members'):
        recover_draw_archive(receipt,raw.getvalue())


def test_evidence_preserves_input_values_and_exact_hashes():
    from hashlib import sha256
    receipt,out=fixture()
    training=pd.DataFrame([{k:'original' for k in TRAINING_FIELDS}])
    files=simulation_evidence(receipt,out,training)
    meta=json.loads(files['nba_simulation_evidence.json'])
    assert meta['training_input_rows']==1
    assert all(sha256(files[k]).hexdigest()==v for k,v in meta['files'].items())
    assert b'original' in files['nba_simulation_training.csv']
    recover_draw_archive(files['nba_simulation.json'],files['nba_simulation_draws.npz'])
    with pytest.raises(ValueError):
        simulation_evidence(receipt,out,training.drop(columns='daily_points'))
