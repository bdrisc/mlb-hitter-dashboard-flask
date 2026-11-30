"""Local-only production Gunicorn image test against a disposable populated PostgreSQL database."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import secrets
import time
import uuid
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError
from sqlalchemy.engine import URL
from sqlalchemy import create_engine, text
from tools.phase8_fingerprint import validate_runtime_assets
from tools.phase8_rehearse_postgres import ROOT, assert_local_docker, certified_source, docker, parse_port, read_json, transfer


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--image',default='mlb-hitter-dashboard:phase8-local-qa')
    p.add_argument('--baseline',type=Path,default=ROOT/'phase8_local_fingerprint.json')
    p.add_argument('--sqlite-report',type=Path,default=ROOT/'phase8_sqlite_rehearsal.json')
    p.add_argument('--output',type=Path,default=ROOT/'phase8_production_smoke.json')
    args=p.parse_args()
    assert_local_docker()
    src=certified_source(read_json(args.sqlite_report))
    baseline=read_json(args.baseline)
    if baseline.get('dialect')!='sqlite': raise ValueError('Expected certified SQLite baseline')
    validate_runtime_assets(baseline['assets'])
    image=docker('image','inspect','--format','{{.Id}}',args.image)
    token=uuid.uuid4().hex[:12]; pg='hitter-p8-smoke-db-'+token; web='hitter-p8-smoke-web-'+token
    password=secrets.token_hex(24); secret=secrets.token_hex(32)
    env=os.environ.copy();env['POSTGRES_PASSWORD']=password
    report={'status':'PHASE8_PRODUCTION_SMOKE_FAIL','image_id':image,'checks':{},'cleanup':False,'scope':'Local production Gunicorn image; representative HTTP smoke; no public deployment or migration validation'}
    ids=[]
    def check(name, condition):
        report['checks'][name]=bool(condition)
        if not condition: raise ValueError('Failed check: '+name)
    try:
        cid=docker('run','-d','--rm','--name',pg,'--label','mlb-hitter.phase8=production-smoke','-p','127.0.0.1::5432','-p','127.0.0.1::10000','-e','POSTGRES_DB=hitter_phase8_qa','-e','POSTGRES_USER=hitter_qa','-e','POSTGRES_PASSWORD','postgres:16-alpine',env=env);ids.append(cid)
        port=parse_port(docker('port',cid,'5432/tcp'));http_port=parse_port(docker('port',cid,'10000/tcp'))
        url=URL.create('postgresql+psycopg',username='hitter_qa',password=password,host='127.0.0.1',port=port,database='hitter_phase8_qa')
        engine=create_engine(url,hide_parameters=True,connect_args={'connect_timeout':3})
        try:
            for _ in range(120):
                try:
                    with engine.connect() as c: identity=c.execute(text('SELECT current_database(), current_user')).one()
                except Exception:
                    time.sleep(1);continue
                check('isolated_database_identity',identity[:2]==('hitter_phase8_qa','hitter_qa'));break
            else:raise RuntimeError('PostgreSQL did not become ready')
        finally:engine.dispose()
        counts,schema=transfer(src,url);report['transferred_rows']=counts
        check('transferred_counts',all(counts[k]==v['rows'] for k,v in baseline['tables'].items()))
        check('schema',all(schema.values()))
        child=os.environ.copy();child['DATABASE_URL']=url.set(port=5432).render_as_string(hide_password=False);child['SECRET_KEY']=secret
        wid=docker('run','-d','--rm','--name',web,'--label','mlb-hitter.phase8=production-smoke','--network','container:'+cid,'-e','APP_ENV=production','-e','DATABASE_URL','-e','SECRET_KEY',image,env=child);ids.append(wid)
        base=f'http://127.0.0.1:{http_port}';opener=build_opener(ProxyHandler({}))
        def get(path):
            try:
                with opener.open(base+path,timeout=20) as r:return r.status,r.headers,r.read()
            except HTTPError as e:return e.code,e.headers,e.read()
        def payload(path):
            status,_,body=get(path);check(path,status==200);return json.loads(body)
        for _ in range(90):
            try:
                status,_,body=get('/api/v1/live')
                if status==200:break
            except OSError:pass
            time.sleep(1)
        else:raise RuntimeError('Production HTTP server did not become ready')
        live=json.loads(body);check('release_version',live.get('version')=='phase-8-local-rc')
        check('database_ready',payload('/api/v1/ready').get('status')=='ready')
        for season,expected in ((2025,673),(2026,662)):
            check(f'directory_{season}',payload(f'/api/v1/hitters?season={season}&limit=3000')['count']==expected)
        a=payload('/api/v1/hitters/592450/analysis?season=2026');s=payload('/api/v1/hitters/592450/stats?season=2026');v=payload('/api/v1/hitters/592450/visuals?season=2026');m=payload('/api/v1/hitters/592450/swing-mechanics?season=2026')
        check('judge_cross_module_counts',a['selected_pitches']==v['sample']['pitch_rows']==m['bat_tracking']['overall']['pitches'] and a['selected_pitches']>0)
        from app.services.savant_advanced_swing import published_advanced
        expected_advanced=published_advanced(592450,2026,is_full_season=True)
        check('judge_published_advanced_swing',expected_advanced.get('status')=='published_full_season' and m.get('published_advanced_swing')==expected_advanced)
        filtered_m=payload('/api/v1/hitters/592450/swing-mechanics?season=2026&pitcher_hand=R')
        check('advanced_swing_filtered_scope',filtered_m.get('published_advanced_swing')=={'status':'not_applicable_filtered_scope'})
        check('judge_stats_parity',all(a['stats'][k]==s[k] for k in a['stats']))
        scores=a['phase7_scores'];check('judge_scores',round(scores['decision_plus']['display_index'])==102 and round(scores['respected_plus']['score'])==114)
        b=payload('/api/v1/hitters/592450/analysis?season=2026&pitcher_hand=R');check('filtered_scores',b['phase7_scores']==scores and b['selected_pitches']<=a['selected_pitches'])
        for path in ('/hitter-dashboard','/contact-explorer/','/projection-lab/','/projection-lab/cohort.json'):
            status,headers,_=get(path);check(path,status==200 and headers.get('X-Content-Type-Options')=='nosniff')
            if path=='/contact-explorer/':check('same_origin_embed',headers.get('X-Frame-Options')=='SAMEORIGIN')
        for path in ('/projection-lab/engine.py','/projection-lab/integration_manifest.json'):
            check('private '+path,get(path)[0]==404)
        check('invalid_filter',get('/api/v1/hitters/592450/analysis?season=2026&pitcher_hand=X')[0]==400)
        check('non_root',int(docker('exec',wid,'id','-u'))!=0)
        code='import hashlib,json,sys,pathlib; print(json.dumps({p:hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() for p in json.loads(sys.argv[1])}))'
        actual=json.loads(docker('exec',wid,'python','-c',code,json.dumps(list(baseline['assets']))))
        check('all_image_asset_hashes',actual=={k:v['sha256'] for k,v in baseline['assets'].items()})
        check('pip_check',bool(docker('exec',wid,'python','-m','pip','check')))
        lock=docker('exec',wid,'python','-m','pip','freeze'); (ROOT/'phase8_runtime_lock.txt').write_text(lock+'\n',encoding='utf-8')
        report['runtime_lock']='phase8_runtime_lock.txt';report['status']='PHASE8_PRODUCTION_SMOKE_PASS'
    except Exception as e:
        report['error']=str(e).replace(password,'[redacted]').replace(secret,'[redacted]')[:1500]
    finally:
        cleanup=True
        for cid in reversed(ids):
            try:docker('rm','-f','-v',cid)
            except Exception:
                # --rm may have already cleaned up an exited container.
                try: exists=cid in docker('ps','-aq','--no-trunc','--filter','id='+cid).splitlines()
                except Exception: exists=True
                if exists:cleanup=False
        report['cleanup']=cleanup
        if not cleanup:report['status']='PHASE8_PRODUCTION_SMOKE_FAIL'
        args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8');print(json.dumps(report,indent=2))
    return int(report['status']!='PHASE8_PRODUCTION_SMOKE_PASS')

if __name__=='__main__':raise SystemExit(main())
