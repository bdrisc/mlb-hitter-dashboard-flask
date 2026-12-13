"""Export only the existing public cohort from a fresh schema-6 private cache.
Does not write to private data or copy league-wide pitch records or audit files.
"""
from contextlib import closing
from pathlib import Path
import argparse, gzip, hashlib, json, sqlite3, tempfile, os

DB='swing_timing.sqlite3'; MANIFEST='swing_timing_manifest.json'; SEAL='swing_timing_parity.json'

def sha(p):
    h=hashlib.sha256()
    with Path(p).open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()

def digest(b):return hashlib.sha256(b).hexdigest()
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(p,x):p.write_text(json.dumps(x,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def check(ok,msg):
    if not ok:raise ValueError(msg)

def fresh(root):
    db=root/'instance/hitter_dashboard.sqlite3';cache=root/'instance/private_swing_timing';a=read(cache/'audit.json');s=db.stat()
    check(a['schema']==6 and a['status']=='PASS_REVIEW_BUILD' and not a['validation_errors'],'Unverified private timing cache')
    check(a['source']=={'file':db.name,'bytes':s.st_size,'mtime_ns':s.st_mtime_ns} and not any(Path(str(db)+x).exists() for x in ('-wal','-journal')),'Private cache stale or database writer active; refresh private cache first')
    return db,cache,a

def export(root,folder):
    root=root.resolve(strict=True);folder=folder.resolve(strict=True)
    check(root not in folder.parents and folder not in root.parents,'Use a separate public staging directory')
    db,cache,a=fresh(root);audit_hash=sha(cache/'audit.json');snap=read(folder/'manifest.json');snapshot_hash=sha(folder/'manifest.json')
    cohort={int(p['mlbam_id']):int(p['pitch_rows']) for p in snap['cohort']}
    check(snap['season']==2026 and snap['status']=='PUBLIC_HITTER_SNAPSHOT_PREPARED' and snap['exact_selected_row_parity'] and len(cohort)==100,'Expected existing sealed top-100 2026 snapshot')
    check(sum(cohort.values())==snap['tables']['pitches'],'Snapshot pitch count mismatch')
    check(snap['source_coverage']['2026']['pitch_rows']==a['seasons']['2026']['pitches'] and snap['source_coverage']['2026']['hitter_seasons']==a['seasons']['2026']['hitters'],'Private league coverage differs from snapshot; refresh snapshot first')
    for f in ('hitter_demo.sqlite3','league_zone_reference_2026.json'):
        check(sha(folder/f)==snap['files'][f]['sha256'],'Snapshot hash mismatch: '+f)
    base=read(folder/'parity_report.json');check(base['status']=='PUBLIC_HITTER_PARITY_PASS' and not base['failures'] and base['hitters']==100 and base['requests_compared']==6000 and base['snapshot_manifest_sha256']==snapshot_hash and base['support_sha256']==sha(folder/'public_reference_support.json'),'Existing snapshot parity seal invalid')
    profiles=read(cache/'2026/manifest.json');rows=read(cache/'2026/rows_manifest.json')
    check(set(profiles)==set(rows) and len(profiles)==a['seasons']['2026']['hitters'],'Private profile registry mismatch')
    check(not any((folder/f).exists() for f in (DB,MANIFEST,SEAL)),'Use a clean release candidate; timing sidecar already exists')
    # Confirm public physical pitch keys match the private timing sidecar exactly.
    sql='SELECT game_pk,at_bat_number,pitch_number FROM pitches WHERE batter_id=?'
    def ro(p):return sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True)
    fd,name=tempfile.mkstemp(prefix='.timing-',suffix='.sqlite3',dir=folder);os.close(fd);tmp=Path(name)
    try:
        with closing(ro(folder/'hitter_demo.sqlite3')) as pub, closing(ro(db)) as src, closing(sqlite3.connect(tmp)) as out:
            check(dict(pub.execute('SELECT batter_id,count(*) FROM pitches GROUP BY batter_id'))==cohort,'Actual public cohort differs from manifest')
            check(pub.execute('SELECT DISTINCT season FROM games').fetchall()==[(2026,)],'Unexpected public season')
            for table in ('pitches','games'):
                check([r[1] for r in pub.execute(f'PRAGMA table_info({table})')]==[r[1] for r in src.execute(f'PRAGMA table_info({table})')], 'Snapshot/source column mismatch: '+table)
            public_games=pub.execute('SELECT * FROM games ORDER BY game_pk').fetchall()
            private_games=src.execute("SELECT * FROM games WHERE season=2026 AND game_type='R' ORDER BY game_pk").fetchall()
            # The snapshot can omit games without cohort pitches.
            gi=[r[1] for r in pub.execute('PRAGMA table_info(games)')].index('game_pk')
            selected_games={r[gi] for r in public_games}
            check(public_games==[r for r in private_games if r[gi] in selected_games],'Public game rows differ from current private source')
            out.execute('CREATE TABLE timing_profiles (mlbam_id INTEGER PRIMARY KEY,pitch_count INTEGER NOT NULL, rows BLOB NOT NULL, benchmark TEXT NOT NULL,rows_sha256 TEXT NOT NULL)')
            out.execute('CREATE TABLE timing_meta (name TEXT PRIMARY KEY,value TEXT NOT NULL)')
            out.execute('INSERT INTO timing_meta VALUES (?,?)',('benchmarks',json.dumps(a['seasons']['2026']['benchmarks'],allow_nan=False)))
            for pid,n in sorted(cohort.items()):
                b=str(pid);p=(cache/'2026'/f'{b}.json').read_bytes();blob=(cache/'2026'/f'{b}.rows.json.gz').read_bytes()
                check(digest(p)==profiles[b] and digest(blob)==rows[b],f'Private cache digest mismatch: {pid}')
                obj=json.loads(p);frame=json.loads(gzip.decompress(blob))
                check((obj['schema'],obj['season'],obj['mlbam_id'],obj['overall']['pitches'])==(6,2026,pid,n),'Profile identity mismatch')
                keys={(r['game_pk'],r['at_bat_number'],r['pitch_number']) for r in frame}
                check(len(frame)==len(keys)==n and all(r['batter_id']==pid for r in frame),'Timing rows malformed')
                native=set(pub.execute(sql,(pid,)))
                source=set(src.execute('SELECT p.game_pk,p.at_bat_number,p.pitch_number FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=2026 AND g.game_type=\'R\'',(pid,)))
                check(keys==native==source and len(native)==n,f'Exact physical pitch key mismatch: {pid}')
                public_rows=pub.execute('SELECT * FROM pitches WHERE batter_id=? ORDER BY game_pk,at_bat_number,pitch_number',(pid,)).fetchall()
                source_rows=src.execute("SELECT p.* FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=2026 AND g.game_type='R' ORDER BY p.game_pk,p.at_bat_number,p.pitch_number",(pid,)).fetchall()
                check(public_rows==source_rows,f'Public pitch values differ from current private source: {pid}')
                out.execute('INSERT INTO timing_profiles VALUES (?,?,?,?,?)',(pid,n,blob,json.dumps(obj['benchmark'],allow_nan=False),rows[b]))
            out.commit();check(out.execute('PRAGMA integrity_check').fetchall()==[('ok',)],'Sidecar integrity check failed')
        fresh(root);check(sha(cache/'audit.json')==audit_hash and sha(folder/'manifest.json')==snapshot_hash,'Source changed during export')
        check(tmp.stat().st_size<100*1024*1024,'Sidecar exceeds GitHub file limit')
        m={'status':'PUBLIC_TIMING_PREPARED','schema':6,'season':2026,'snapshot_manifest_sha256':snapshot_hash,'sidecar_sha256':sha(tmp),'bytes':tmp.stat().st_size,'pitch_rows':sum(cohort.values()),'pitch_counts':{str(k):v for k,v in cohort.items()},'reference_scope':'full league 2026 private reference; selected player pitch rows only'}
        tmp.rename(folder/DB);write(folder/MANIFEST,m);print(json.dumps({'status':m['status'],'hitters':len(cohort),'pitch_rows':m['pitch_rows'],'bytes':m['bytes']}),flush=True);return m
    finally:
        if tmp.exists():tmp.unlink()

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--private-root',type=Path,required=True);p.add_argument('--snapshot',type=Path,required=True);v=p.parse_args();export(v.private_root,v.snapshot)
