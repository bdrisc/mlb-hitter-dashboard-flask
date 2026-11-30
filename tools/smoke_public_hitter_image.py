"""Build and validate a separate, memory-capped public image on local Docker only."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import secrets
import time
import uuid
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError
from app.services.public_snapshot import load_snapshot, require_parity_seal, sha256
from tools.audit_public_hitter_snapshot import compare
from tools.phase8_rehearse_postgres import ROOT, assert_local_docker, docker, parse_port


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline',type=Path,default=ROOT/'final_local_fingerprint.json')
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    output=a.output.resolve()
    if output.exists():raise FileExistsError('Use a new report filename')
    assert_local_docker()
    folder=ROOT/'public_release_verified'
    snap=load_snapshot(folder);require_parity_seal(folder)
    baseline=json.loads(a.baseline.read_text(encoding='utf-8'))
    assets=baseline['assets']
    if len(assets)!=51 or any(not (ROOT/k).is_file() or sha256(ROOT/k)!=v['sha256'] for k,v in assets.items()):
        raise ValueError('Original 51 frozen asset hashes must match before build')
    seal=sha256(folder/'parity_report.json')
    # Never point this process at a cloud database. Verify full source hash locally.
    source=ROOT/'instance/hitter_dashboard.sqlite3'
    original=sha256(source)
    if original!=json.loads((folder/'parity_report.json').read_text(encoding='utf-8'))['source_database_sha256']:
        raise ValueError('Full local database differs from parity seal; stop Flask and reverify')
    tag='mlb-hitter-dashboard:public-2026-v1'
    report={'status':'PUBLIC_HITTER_IMAGE_FAIL','checks':{},'requests_compared':0,'memory_limit_mib':512,'cleanup':False}
    cid=None; secret=secrets.token_hex(32)
    def check(name,ok):
        report['checks'][name]=bool(ok)
        if not ok:raise ValueError('Failed: '+name)
    try:
        docker('build','-f','Dockerfile.public','-t',tag,'.')
        image=docker('image','inspect','--format','{{.Id}}',tag);report['image_id']=image
        env=os.environ.copy();env['SECRET_KEY']=secret
        cid=docker('run','-d','--name','hitter-public-smoke-'+uuid.uuid4().hex[:12], '--label','mlb-hitter.public=local-smoke','--memory','512m','--memory-swap','512m','--read-only','--tmpfs','/tmp:rw,nosuid,size=64m','-p','127.0.0.1::10000','-e','SECRET_KEY',image,env=env)
        port=parse_port(docker('port',cid,'10000/tcp'));base=f'http://127.0.0.1:{port}'
        opener=build_opener(ProxyHandler({}))
        def get(path):
            try:
                with opener.open(base+path,timeout=90) as r:return r.status,r.headers,r.read()
            except HTTPError as e:return e.code,e.headers,e.read()
        def payload(path):
            status,_,body=get(path)
            if status!=200:raise ValueError(f'HTTP {status}: {path}')
            return json.loads(body)
        for _ in range(120):
            try:
                if get('/api/v1/ready')[0]==200:break
            except OSError:pass
            time.sleep(1)
        else:raise RuntimeError('Production container not ready')
        check('production_version',payload('/api/v1/live')['version']=='public-2026-v1')
        check('nonroot',int(docker('exec',cid,'id','-u'))!=0)
        check('2026_only',payload('/api/v1/seasons')=={'seasons':[2026]})
        ids=[r['mlbam_id'] for r in snap['manifest']['cohort']]
        d=payload('/api/v1/hitters?season=2026&limit=1000')
        check('exact_50_directory',d['count']==50 and {r['mlbam_id'] for r in d['hitters']}==set(ids))
        check('no_2025_registry',payload('/api/v1/hitters?season=2025')['count']==0)
        check('excluded_hitter_404',get('/api/v1/hitters/592450/analysis?season=2026')[0]==404)
        check('invalid_filter_400',get(f'/api/v1/hitters/{ids[0]}/analysis?season=2026&pitcher_hand=X')[0]==400)
        for path in ('/','/hitter-dashboard','/contact-explorer/','/contact-explorer/?compact=1','/projection-lab/','/projection-lab/cohort.json'):
            status,headers,_=get(path);check('route '+path,status==200 and headers.get('X-Content-Type-Options')=='nosniff')
        for path in ('/projection-lab/engine.py','/projection-lab/integration_manifest.json','/public_release_verified/hitter_demo.sqlite3'):
            check('restricted '+path,get(path)[0]==404)
        js=get('/contact-explorer/assets/explorer.js?compact=1');check('compact_explorer',js[0]==200 and b'Average Exit Velocity' not in js[2] and b'b[1]>=20&&b[1]<=40' in js[2])
        # Verify every frozen asset plus every sealed snapshot file in the image.
        expected={k:v['sha256'] for k,v in assets.items()}
        for k in ('hitter_demo.sqlite3','manifest.json','league_zone_reference_2026.json','public_reference_support.json','parity_report.json'):
            expected['public_release_verified/'+k]=sha256(folder/k)
        code='import hashlib,json,sys,pathlib;print(json.dumps({p:hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() for p in json.loads(sys.argv[1])}))'
        actual=json.loads(docker('exec',cid,'python','-c',code,json.dumps(list(expected))))
        check('all_56_frozen_hashes',actual==expected)
        code="from pathlib import Path; import json; print(json.dumps(sorted(str(p.relative_to('/app')) for p in Path('/app').rglob('*') if p.is_file() and p.suffix in ('.sqlite','.sqlite3','.db'))))"
        check('only_public_database',json.loads(docker('exec',cid,'python','-c',code))==['public_release_verified/hitter_demo.sqlite3'])
        check('pip_check',bool(docker('exec',cid,'python','-m','pip','check')))
        from app import create_app
        from app.extensions import db
        local=create_app({'APP_ENV':'development','TESTING':True,'PUBLIC_HITTER_SNAPSHOT_DIR':str(folder)})
        try:
            client=local.test_client()
            for rank,pid in enumerate(ids,1):
                print(f'Production image parity {rank}/50: {pid}',flush=True)
                scenarios=[{}, {'zones':'1,5,9','count':'0-0,1-0'}, {'zones':'11,14','count':'1-2,2-2','pitcher_hand':'R'}]
                for params in scenarios:
                    routes=['analysis','visuals','swing-mechanics','decision-quality']+(['profile','stats'] if not params else [])
                    for route in routes:
                        path=f'/api/v1/hitters/{pid}/{route}?'+urlencode({'season':2026,**params})
                        l=client.get(path)
                        if l.status_code!=200:raise ValueError(f'Local verified endpoint {l.status_code}: {path}')
                        diff=compare(l.get_json(),payload(path));report['requests_compared']+=1
                        if diff:raise ValueError(f'Image parity difference: {path} {diff}')
            check('all_700_endpoint_pairs',report['requests_compared']==700)
        finally:
            with local.app_context():db.session.remove();db.engine.dispose()
        report['memory_usage']=docker('stats','--no-stream','--format','{{.MemUsage}}',cid)
        peak=docker('exec',cid,'sh','-c','if [ -r /sys/fs/cgroup/memory.peak ]; then cat /sys/fs/cgroup/memory.peak; elif [ -r /sys/fs/cgroup/memory/memory.max_usage_in_bytes ]; then cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes; else echo unavailable; fi')
        report['memory_peak_bytes']=int(peak) if peak.isdigit() else None
        state=json.loads(docker('inspect','--format','{{json .State}}',cid))
        check('running_not_oom',state['Running'] and not state['OOMKilled'])
        check('source_and_seal_unchanged',sha256(source)==original and sha256(folder/'parity_report.json')==seal)
        report['status']='PUBLIC_HITTER_IMAGE_PASS'
    except Exception as exc:
        report['error']=str(exc).replace(secret,'[redacted]')[:1500]
    finally:
        try:
            if cid:docker('rm','-f',cid)
            report['cleanup']=True
        except Exception:report['status']='PUBLIC_HITTER_IMAGE_FAIL'
        report['scope']='Local Docker only; sequential HTTP parity under 512 MiB limit; no hosted or concurrent load certification.'
        output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report,indent=2))
    return int(report['status']!='PUBLIC_HITTER_IMAGE_PASS')

if __name__=='__main__':raise SystemExit(main())
