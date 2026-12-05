import io,json
from zipfile import ZipFile
import pytest
from nfl_pass_rush_packet import build_packet,open_packet,sha

COMMIT='a'*40

def fixture(tmp_path):
    c,d,i=b'contest',b'daily',b'identity';source=b'prior stats'
    (tmp_path/'player_2026.csv').write_bytes(source)
    (tmp_path/'summary.json').write_text(json.dumps({'provenance':{'player_2026':{'sha256':sha(source)}}}))
    r=json.dumps({'hashes':{'contest':sha(c),'daily':sha(d),'identities':sha(i),'history':{'player_2026':sha(source)}}}).encode()
    return r,c,d,i

def test_packet_reproducible_and_independent_of_source_refresh(tmp_path):
    inputs=fixture(tmp_path);p=build_packet(*inputs,tmp_path,model_commit=COMMIT)
    assert p==build_packet(*inputs,tmp_path,model_commit=COMMIT)
    (tmp_path/'player_2026.csv').write_bytes(b'new source')
    d=open_packet(p,expected_commit=COMMIT,expected_sha256=sha(p))
    assert d['history/player_2026.csv']==b'prior stats'
    with pytest.raises(ValueError,match='Historical source mismatch'):build_packet(*inputs,tmp_path,model_commit=COMMIT)

def test_wrong_version_or_digest(tmp_path):
    p=build_packet(*fixture(tmp_path),tmp_path,model_commit=COMMIT)
    with pytest.raises(ValueError,match='Wrong model'):open_packet(p,expected_commit='b'*40)
    with pytest.raises(ValueError,match='Packet digest'):open_packet(p,expected_commit=COMMIT,expected_sha256='0'*64)

def test_unexpected_zip_member(tmp_path):
    p=build_packet(*fixture(tmp_path),tmp_path,model_commit=COMMIT);b=io.BytesIO(p)
    with ZipFile(b,'a') as z:z.writestr('../unknown',b'bad')
    with pytest.raises(ValueError,match='Packet manifest'):open_packet(b.getvalue(),expected_commit=COMMIT)
