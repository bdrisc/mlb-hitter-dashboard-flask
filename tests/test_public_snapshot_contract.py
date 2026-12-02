import json
import sqlite3
from pathlib import Path
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError
from app.services.public_snapshot import read_only_url, sha256, load_snapshot, require_parity_seal


def test_public_sqlite_uri_is_read_only(tmp_path):
    p=tmp_path/'sample with space.sqlite3'
    c=sqlite3.connect(p)
    try:
        c.execute('CREATE TABLE sample(id integer)');c.execute('INSERT INTO sample VALUES (1)');c.commit()
    finally:c.close()
    before=sha256(p)
    e=create_engine(read_only_url(p))
    try:
        with e.connect() as c:
            assert c.execute(text('SELECT id FROM sample')).scalar()==1
            with pytest.raises(DBAPIError):c.execute(text('UPDATE sample SET id=2'))
    finally:e.dispose()
    assert sha256(p)==before


@pytest.mark.parametrize('size', [50, 100])
def test_public_reference_and_seal_contract(tmp_path, size):
    folder=tmp_path
    db=folder/'hitter_demo.sqlite3';db.write_bytes(b'fixture-only')
    ref=folder/'league_zone_reference_2026.json'
    ref.write_text(json.dumps({'season':2026,'source_pitch_rows':716792,'cells':[{'batter_side':s,'zone':z,'pitches':10,'swings':5,'whiffs':1} for s in 'LR' for z in (*range(1,10),11,12,13,14)]}))
    manifest=folder/'manifest.json'
    manifest.write_text(json.dumps({'status':'PUBLIC_HITTER_SNAPSHOT_PREPARED','season':2026,'exact_selected_row_parity':True,'cohort':[{'mlbam_id':i} for i in range(1,size+1)],'tables':{'hitter_seasons':size},'source_coverage':{'2026':{'pitch_rows':716792}},'files':{p.name:{'bytes':p.stat().st_size,'sha256':sha256(p)} for p in (db,ref)}}))
    support=folder/'public_reference_support.json'
    support.write_text(json.dumps({'schema_version':1,'snapshot_manifest_sha256':sha256(manifest),'decision_reference':{str(i):[[0,0,'R',100,50]] for i in range(1,size+1)},'scoring_rows':[]}))
    result=load_snapshot(folder)
    assert len(result['zone_reference'])==26 and len(result['decision_reference'])==size
    (folder/'parity_report.json').write_text(json.dumps({'status':'PUBLIC_HITTER_PARITY_PASS','failures':[],'hitters':size,'requests_compared':size*60,'snapshot_manifest_sha256':sha256(manifest),'support_sha256':sha256(support)}))
    require_parity_seal(folder)
    seal=folder/'parity_report.json'
    report=json.loads(seal.read_text())
    seal.write_text(json.dumps({**report,'requests_compared':size*60-1}))
    with pytest.raises(ValueError):require_parity_seal(folder)
    seal.write_text(json.dumps(report))
    support.write_text(support.read_text()+' ')
    with pytest.raises(ValueError):require_parity_seal(folder)
    ref.write_text('{}')
    with pytest.raises(ValueError):load_snapshot(folder)
