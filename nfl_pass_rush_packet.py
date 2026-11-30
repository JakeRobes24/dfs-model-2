"""Immutable, private NFL pass/rush research receipt input packet.

Byte integrity is not proof of pre-lock timing. Keep original inputs private.
"""
import hashlib
import io
import json
import re
import tempfile
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED,ZipInfo
from nfl_pass_rush_grade import grade

MAX_MEMBER=128*1024*1024
MAX_TOTAL=512*1024*1024
SCHEMA='nfl-pass-rush-input-packet-v1'

def sha(raw):return hashlib.sha256(raw).hexdigest()

def _names(receipt):
    h=receipt['hashes']['history']
    if not isinstance(h,dict) or not h or not all(re.fullmatch(r'(?:schedule|players|(?:player|snaps|pressure)_\d{4})',k) and isinstance(v,str) and re.fullmatch('[0-9a-f]{64}',v) for k,v in h.items()):
        raise ValueError('Invalid history names or hashes')
    return {'receipt.json','contest.csv','daily.csv','identities.csv','history/summary.json',*(f'history/{k}.csv' for k in h)}

def _validate(data):
    r=json.loads(data['receipt.json'])
    if set(data)!=_names(r):raise ValueError('Unexpected packet members')
    h=r['hashes']
    for k in ('contest','daily','identities'):
        if sha(data[k+'.csv'])!=h[k]:raise ValueError('Original input mismatch: '+k)
    provenance=json.loads(data['history/summary.json'])['provenance']
    if set(provenance)!=set(h['history']):raise ValueError('History manifest scope mismatch')
    for k,v in h['history'].items():
        if provenance[k]['sha256']!=v or sha(data['history/'+k+'.csv'])!=v:raise ValueError('Historical source mismatch: '+k)
    return r

def build_packet(receipt_raw,contest_raw,daily_raw,identity_raw,archive,*,model_commit):
    if not isinstance(model_commit,str) or not re.fullmatch('[0-9a-f]{40}',model_commit):raise ValueError('Exact model commit required')
    r=json.loads(receipt_raw)
    data={'receipt.json':receipt_raw,'contest.csv':contest_raw,'daily.csv':daily_raw,'identities.csv':identity_raw}
    for name in sorted(_names(r)-set(data)):
        p=archive/name.removeprefix('history/')
        if p.stat().st_size>MAX_MEMBER:raise ValueError('Oversized history source')
        data[name]=p.read_bytes()
    _validate(data)
    if any(len(v)>MAX_MEMBER for v in data.values()) or sum(map(len,data.values()))>MAX_TOTAL:raise ValueError('Oversized packet')
    manifest={'schema':SCHEMA,'model_commit':model_commit,'sha256':{k:sha(v) for k,v in data.items()}}
    data['manifest.json']=json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()
    buf=io.BytesIO()
    with ZipFile(buf,'w',compression=ZIP_DEFLATED) as z:
        for k,v in sorted(data.items()):
            info=ZipInfo(k,(1980,1,1,0,0,0));info.compress_type=ZIP_DEFLATED
            z.writestr(info,v)
    return buf.getvalue()

def open_packet(raw,*,expected_commit,expected_sha256=None):
    if expected_sha256 is not None and sha(raw)!=expected_sha256:raise ValueError('Packet digest mismatch')
    with ZipFile(io.BytesIO(raw)) as z:
        infos=z.infolist();names=[i.filename for i in infos]
        if len(names)!=len(set(names)) or 'manifest.json' not in names or any(i.file_size>MAX_MEMBER for i in infos) or sum(i.file_size for i in infos)>MAX_TOTAL:raise ValueError('Invalid ZIP members')
        manifest=json.loads(z.read('manifest.json'))
        if manifest.get('schema')!=SCHEMA or manifest.get('model_commit')!=expected_commit or not re.fullmatch('[0-9a-f]{40}',expected_commit):raise ValueError('Wrong model version')
        hashes=manifest['sha256']
        if set(hashes)!=set(names)-{'manifest.json'}:raise ValueError('Packet manifest mismatch')
        receipt=json.loads(z.read('receipt.json'))
        if set(hashes)!=_names(receipt):raise ValueError('Unexpected packet paths')
        data={k:z.read(k) for k in hashes}
    if any(sha(v)!=hashes[k] for k,v in data.items()):raise ValueError('Packet member digest mismatch')
    _validate(data)
    return data

def grade_packet(raw,actuals,*,expected_commit,expected_sha256=None,evidence=None):
    data=open_packet(raw,expected_commit=expected_commit,expected_sha256=expected_sha256)
    with tempfile.TemporaryDirectory() as tmp:
        history=Path(tmp)
        for name,v in data.items():
            if name.startswith('history/'):
                (history/name.removeprefix('history/')).write_bytes(v)
        return grade(data['receipt.json'],history,data['contest.csv'],data['daily.csv'],data['identities.csv'],actuals,evidence=evidence)
