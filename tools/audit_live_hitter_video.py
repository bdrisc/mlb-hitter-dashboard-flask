"""Read-only sequential hosted parity against verified local statistics and video queues."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import time
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, Request
from urllib.error import HTTPError
from app.services.public_snapshot import load_snapshot, require_parity_seal, sha256, read_only_url
from tools.audit_public_hitter_snapshot import compare
from tools.phase8_rehearse_postgres import ROOT


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--baseline',type=Path,default=ROOT/'final_local_fingerprint.json')
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--video-audit',type=Path,default=ROOT/'outputs/public_video_index.audit.json')
    a=p.parse_args()
    output=a.output.resolve()
    if output.exists():raise FileExistsError('Use a new report filename')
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
    video_audit=json.loads(a.video_audit.read_text(encoding='utf-8'))
    sidecar=ROOT/'outputs/public_video_links.candidate.sqlite3'
    if (video_audit.get('status')!='PUBLIC_VIDEO_INDEX_PASS' or not video_audit.get('exact_local_intersection') or video_audit.get('outside_scope_links')!=0 or video_audit.get('hitters')!=50 or video_audit.get('hitters_with_links')!=50 or video_audit.get('snapshot_sha256')!=sha256(folder/'hitter_demo.sqlite3') or video_audit.get('candidate_sha256')!=sha256(sidecar)):
        raise ValueError('Staged sidecar must match the independently audited public candidate')
    report={'status':'LIVE_HITTER_VIDEO_FAIL','checks':{},'requests_compared':0,'video_requests_compared':0,'video_linked_total':0,'snapshot_sha256':video_audit['snapshot_sha256'],'candidate_sha256':video_audit['candidate_sha256'],'release':'public-2026-video-v1','url':'https://mlb-hitter-dashboard-flask.onrender.com'}
    def check(name,ok):
        report['checks'][name]=bool(ok)
        if not ok:raise ValueError('Failed: '+name)
    try:
        base=report['url']
        opener=build_opener(ProxyHandler({}))
        def get(path,headers=None):
            try:
                with opener.open(Request(base+path,headers=headers or {}),timeout=90) as r:return r.status,r.headers,r.read()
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
        check('production_version',payload('/api/v1/live')['version']=='public-2026-video-v1')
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
        for path in ('/data/public_video_links.sqlite3','/outputs/video_links.sqlite3','/scripts/fetch_video_page.mjs'):
            check('restricted '+path,get(path)[0]==404)
        check('video_ui_present',b'pitch-video-section' in get('/hitter-dashboard')[2] and get('/static/hitter-video.js')[0]==200 and get('/static/hitter-video.css')[0]==200)
        from app import create_app
        from app.extensions import db
        local=create_app({'APP_ENV':'development','TESTING':True,'PUBLIC_HITTER_SNAPSHOT_DIR':str(folder)})
        try:
            client=local.test_client()
            for rank,pid in enumerate(ids,1):
                print(f'Hosted statistical parity {rank}/50: {pid}',flush=True)
                scenarios=[{}, {'zones':'1,5,9','count':'0-0,1-0'}, {'zones':'11,14','count':'1-2,2-2','pitcher_hand':'R'}]
                for params in scenarios:
                    routes=['analysis','visuals','swing-mechanics','decision-quality']+(['profile','stats'] if not params else [])
                    for route in routes:
                        path=f'/api/v1/hitters/{pid}/{route}?'+urlencode({'season':2026,**params})
                        l=client.get(path)
                        if l.status_code!=200:raise ValueError(f'Local verified endpoint {l.status_code}: {path}')
                        diff=compare(l.get_json(),payload(path));report['requests_compared']+=1
                        if diff:raise ValueError(f'Hosted parity difference: {path} {diff}')
            check('all_700_endpoint_pairs',report['requests_compared']==700)
        finally:
            with local.app_context():db.session.remove();db.engine.dispose()
        # Compare public video responses directly with the full private database and index.
        private=create_app({'APP_ENV':'development','TESTING':True,'PUBLIC_HITTER_SNAPSHOT_DIR':'',
                            'SQLALCHEMY_DATABASE_URI':read_only_url(source),'VIDEO_INLINE_ENABLED':False,'BEHIND_PROXY':False,
                            'VIDEO_INDEX_PATH':str(ROOT/'outputs/video_links.sqlite3')})
        try:
            client=private.test_client()
            expected={int(row['batter_id']):row for row in video_audit['by_hitter']}
            for rank,pid in enumerate(ids,1):
                print(f'Video parity {rank}/50: {pid}',flush=True)
                basepath=f'/api/v1/hitters/{pid}/videos?season=2026'
                first=payload(basepath)
                if not first['index_ready'] or first['inline_enabled'] or first['linked_pitches']!=expected[pid]['linked'] or first['matching_pitches']!=expected[pid]['pitches']:
                    raise ValueError('Video coverage or public playback policy mismatch: '+str(pid))
                report['video_linked_total']+=first['linked_pitches']
                last=(first['linked_pitches']+first['page_size']-1)//first['page_size']
                scenarios=[('',first),('&page='+str(last),None),
                           ('&outcome=home_run',None),('&zones=11,14&count=1-2,2-2&pitcher_hand=R&outcome=whiff',None)]
                for suffix,remote in scenarios:
                    path=basepath+suffix
                    response=client.get(path)
                    if response.status_code!=200:raise ValueError('Private video endpoint failed: '+path)
                    remote=remote if remote is not None else payload(path)
                    if remote['inline_enabled'] or any(not row['video_url'].startswith('https://baseballsavant.mlb.com/sporty-videos?playId=') for row in remote['pitches']):
                        raise ValueError('Public video URL or playback policy violation: '+path)
                    diff=compare(response.get_json(),remote)
                    report['video_requests_compared']+=1
                    if diff:raise ValueError(f'Video parity difference: {path} {diff}')
                pitch=first['pitches'][0]['pitch_id']
                clip=f'/api/v1/hitters/{pid}/videos/{pitch}/clip'
                if get(clip,{'X-Video-Review':'1'})[0]!=404:raise ValueError('Public inline clip route not blocked')
            check('all_200_video_endpoint_pairs',report['video_requests_compared']==200)
            check('all_public_links',report['video_linked_total']==video_audit['linked'])
            check('excluded_hitter_video_404',get('/api/v1/hitters/592450/videos?season=2026')[0]==404)
            check('2025_video_404',get(f'/api/v1/hitters/{ids[0]}/videos?season=2025')[0]==404)
            check('invalid_video_filter_400',get(f'/api/v1/hitters/{ids[0]}/videos?season=2026&outcome=invalid')[0]==400)
        finally:
            with private.app_context():db.session.remove();db.engine.dispose()
        check('release_still_matches',payload('/api/v1/live')['version']==report['release'])
        check('source_and_seal_unchanged',sha256(source)==original and sha256(folder/'parity_report.json')==seal)
        report['status']='LIVE_HITTER_VIDEO_PASS'
    except Exception as exc:
        report['error']=str(exc)[:1500]
    finally:
        report['scope']='Sequential hosted HTTP comparisons; not exhaustive filter, concurrent load, or individual clip availability certification.'
        output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report,indent=2))
    return int(report['status']!='LIVE_HITTER_VIDEO_PASS')

if __name__=='__main__':raise SystemExit(main())
