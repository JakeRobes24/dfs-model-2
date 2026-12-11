"""Preserve actual shared NBA simulation draws for later prospective grading.

The receipt and exact draw archive remain conditional-on-playing research,
not contest-field odds, authenticated timestamps, or a new optimizer policy.
"""
from hashlib import sha256
from io import BytesIO
import json
from zipfile import ZipFile, BadZipFile

import numpy as np
import pandas as pd

from nba_simulation import OutcomeDraws, simulation_roster_columns

TRAINING_FIELDS=('slate_date','fanduel_id','eligible','daily_minutes','daily_points',
                 'actual_minutes','actual_points','verified_outcome','nba_source',
                 'replay_before_full_slate_tip','replay_captured_at_utc','replay_cutoff_utc')
MAX_BYTES=16*1024*1024
MEMBERS={'ids.npy','minutes.npy','points.npy'}


def verify_draws(receipt, outcomes):
    r=json.loads(receipt)
    if r.get('schema')!=1 or type(r.get('draws')) is not int:
        raise ValueError('Expected original simulation range receipt')
    players=pd.DataFrame(r['players'])
    roster=players[simulation_roster_columns(players)]
    ids=outcomes.fanduel_ids
    minutes,points=outcomes.minutes,outcomes.fd_points
    shape=(r['draws'],len(ids))
    if (not ids.is_unique or not len(ids) or set(ids)!=set(roster.fanduel_id)
            or minutes.shape!=shape or points.shape!=shape
            or minutes.dtype!=np.dtype('float64') or points.dtype!=np.dtype('float64')
            or not np.isfinite(minutes).all() or not np.isfinite(points).all()
            or (minutes<0).any() or (minutes>60).any()):
        raise ValueError('Shared draws do not match the exact candidate identities or dimensions')
    observed=outcomes.lineup_ranges(roster).set_index('lineup')
    expected=pd.DataFrame(r['ranges']).set_index('lineup')
    cols=['fd_p10','fd_p50','fd_p90','fd_stddev']
    if (not expected.index.is_unique or set(expected.index)!=set(observed.index)
            or not np.allclose(observed.loc[expected.index,cols].to_numpy(),
                               expected[cols].to_numpy(dtype=float),rtol=0,atol=1e-9)):
        raise ValueError('Shared draws do not reproduce archived candidate ranges')
    return outcomes.compare_lineups(roster)


def draw_archive(receipt, outcomes):
    pairs=verify_draws(receipt,outcomes)
    if outcomes.minutes.nbytes+outcomes.fd_points.nbytes>MAX_BYTES-65536:
        raise ValueError('Shared draw packet exceeds the checkpoint budget')
    raw=BytesIO()
    np.savez_compressed(raw,ids=np.asarray(outcomes.fanduel_ids,dtype=str),
                        minutes=outcomes.minutes,points=outcomes.fd_points)
    data=raw.getvalue()
    if len(data)>MAX_BYTES:
        raise ValueError('Shared draw archive exceeds the checkpoint budget')
    return data,pairs


def recover_draw_archive(receipt, raw):
    if not isinstance(raw,bytes) or not 0<len(raw)<=MAX_BYTES:
        raise ValueError('Invalid shared draw archive size')
    try:
        with ZipFile(BytesIO(raw)) as archive:
            infos=archive.infolist()
            if len(infos)!=3 or {i.filename for i in infos}!=MEMBERS or sum(i.file_size for i in infos)>MAX_BYTES:
                raise ValueError('Invalid shared draw members or size')
            # Reject incompatible array headers before materializing any payload.
            for info in infos:
                with archive.open(info) as stream:
                    version=np.lib.format.read_magic(stream)
                    if version!=(1,0):
                        raise ValueError('Unsupported shared draw array format')
                    shape,fortran,dtype=np.lib.format.read_array_header_1_0(stream)
                    if (fortran or dtype.hasobject or len(shape)!=(1 if info.filename=='ids.npy' else 2)
                            or any(n<1 for n in shape)
                            or (info.filename=='ids.npy' and dtype.kind!='U')
                            or (info.filename!='ids.npy' and dtype!=np.dtype('float64'))
                            or dtype.itemsize*__import__('math').prod(shape)>MAX_BYTES):
                        raise ValueError('Invalid shared draw array header')
        with np.load(BytesIO(raw),allow_pickle=False) as data:
            out=OutcomeDraws(pd.Index(data['ids']),data['minutes'],data['points'])
    except (BadZipFile,EOFError,OSError,OverflowError) as exc:
        raise ValueError('Unreadable shared draw archive') from exc
    verify_draws(receipt,out)
    return out


def simulation_evidence(receipt, outcomes, training):
    if not set(TRAINING_FIELDS)<=set(training):
        raise ValueError('Exact simulation training fields are required')
    raw=receipt.encode() if isinstance(receipt,str) else receipt
    draws,pairs=draw_archive(raw,outcomes)
    # Preserve the ordered values actually presented to the simulator, not a
    # reconstructed provider publication or a claim that all rows were accepted.
    prior=training[list(TRAINING_FIELDS)].to_csv(index=False).encode()
    if len(prior)>4*1024*1024:
        raise ValueError('Simulation training evidence exceeds the checkpoint budget')
    pair_bytes=pairs.to_csv(index=False).encode()
    files={'nba_simulation.json':raw,'nba_simulation_draws.npz':draws,
           'nba_simulation_training.csv':prior,'nba_simulation_pairs.csv':pair_bytes}
    files['nba_simulation_evidence.json']=json.dumps(
        {'schema':1,'files':{name:sha256(value).hexdigest() for name,value in files.items()},
         'training_input_rows':len(training),'warning':'Conditional played outcomes, not field odds or proof of capture time.'},
        sort_keys=True,allow_nan=False).encode()
    return files
