"""Freeze supplemental full-league references and compare every selected hitter via Flask.
Both inputs are opened read-only. The new directory exists only on a passing audit.
"""
from __future__ import annotations
import argparse
import json
import math
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from app.services.public_snapshot import verified_manifest, read_only_connection, read_only_url, sha256


def write_json(path, obj):
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')


def compare(a,b,path='$'):
    if type(a) != type(b):
        return path if not (type(a) in (int,float) and type(b) in (int,float) and math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-12)) else None
    if isinstance(a,dict):
        if a.keys()!=b.keys():return path+' keys'
        for k in a:
            diff=compare(a[k],b[k],f'{path}.{k}')
            if diff:return diff
    elif isinstance(a,list):
        if len(a)!=len(b):return path+' length'
        for i,(x,y) in enumerate(zip(a,b)):
            diff=compare(x,y,f'{path}[{i}]')
            if diff:return diff
    elif isinstance(a,float):
        if not math.isclose(a,b,rel_tol=1e-12,abs_tol=1e-12):return path
    elif a!=b:return path
    return None


def audit(source_path,candidate_path,output_path,report_path):
    from app import create_app
    from app.extensions import db
    from app.models import Game, Pitch
    from app.services.league_zone_reference import reference_query
    from app.services.phase7_queries import decision_reference_query
    from app.services.phase2_queries import fetch_scoring_row
    from app.services.traditional_scoring import load_ledger, verify_event
    source_path=Path(source_path).resolve(strict=True)
    candidate, manifest=verified_manifest(candidate_path)
    output=Path(output_path).resolve();report_path=Path(report_path).resolve()
    if output.exists() or report_path.exists():raise FileExistsError('Use a new output directory and report filename.')
    if source_path==candidate/'hitter_demo.sqlite3' or candidate in output.parents or output in candidate.parents:
        raise ValueError('Source, candidate and output must be separate')
    if not output.parent.is_dir():raise ValueError('Output parent must exist')
    if not report_path.parent.is_dir() or output in report_path.parents or candidate in report_path.parents:
        raise ValueError('Report must be outside both snapshot directories')
    for suffix in ('-wal','-journal'):
        if Path(str(source_path)+suffix).exists():raise ValueError('Stop Flask and close local database writers before auditing.')
    before=sha256(source_path)
    ids=[p['mlbam_id'] for p in manifest['cohort']]
    local=create_app({'APP_ENV':'development','TESTING':True,'PUBLIC_HITTER_SNAPSHOT_DIR':'','SQLALCHEMY_DATABASE_URI':read_only_url(source_path)})
    stage=Path(tempfile.mkdtemp(prefix='.public-parity-',dir=output.parent))
    report={'status':'PUBLIC_HITTER_PARITY_FAIL','season':2026,'hitters':len(ids),'requests_compared':0,'filters_per_hitter':0,'failures':[]}
    demo=None
    try:
        for filename in ('hitter_demo.sqlite3','league_zone_reference_2026.json','manifest.json'):
            shutil.copy2(candidate/filename,stage/filename)
        # Verify reference against the live full-league query, not the subset.
        with local.app_context():
            cells=[dict(zip(('batter_side','zone','pitches','swings','whiffs'),r)) for r in db.session.execute(reference_query(Pitch.__table__,Game.__table__,2026))]
            cells.sort(key=lambda r:(r['batter_side'],r['zone']))
            saved=json.loads((stage/'league_zone_reference_2026.json').read_text(encoding='utf-8'))['cells']
            if compare(cells,saved):raise ValueError('Frozen full-league heatmap reference mismatch')
            reference={str(pid):sorted([[int(r.balls),int(r.strikes),r.pitcher_throws,int(r.n),int(r.z or 0)] for r in db.session.execute(decision_reference_query(pid,2026))]) for pid in ids}
            support=[]
            for entry in load_ledger()['strikeout_transfers']:
                if entry['season']==2026 and entry['credited_batter_id'] in ids and entry['batter_id'] not in ids:
                    row=fetch_scoring_row(entry);verify_event(row,entry);support.append(row)
        write_json(stage/'public_reference_support.json',{'schema_version':1,'snapshot_manifest_sha256':sha256(stage/'manifest.json'),'decision_reference':reference,'scoring_rows':support})
        report.update({'heatmap_reference_cells':len(cells),'decision_reference_hitters':len(reference),'scoring_support_rows':len(support),'support_sha256':sha256(stage/'public_reference_support.json')})
        demo=create_app({'APP_ENV':'development','TESTING':True,'PUBLIC_HITTER_SNAPSHOT_DIR':str(stage)})
        with demo.app_context():
            # Attempt a no-op write. Even zero-row updates must be refused.
            from sqlalchemy import text
            from sqlalchemy.exc import SQLAlchemyError
            try:
                db.session.execute(text('UPDATE players SET mlb_id=mlb_id WHERE 1=0'))
            except SQLAlchemyError as exc:
                if 'readonly' not in str(exc).lower() and 'read-only' not in str(exc).lower():raise
                report['read_only_database']='PASS'
            else:raise ValueError('Public database unexpectedly writable')
            finally:db.session.rollback()
        scenarios=[{}, {'pitcher_hand':'R'}, {'pitcher_hand':'L'}, {'batter_side':'L'}, {'batter_side':'R'}, {'zones':'1,5,9'}, {'zones':'11,12,13,14'}, {'count':'0-2,1-2,2-2,3-2'}, {'zones':'1,5,9','count':'0-0,1-0'}, {'zones':'11,14','count':'1-2,2-2','pitcher_hand':'R'}, {'zones':'2,5,8','count':'0-0,1-1','group_by':'types'}, {'zones':'3,6,9','count':'2-0,3-1','group_by':'velocity','home_away':'away'}, {'date_from':'2026-06-01','date_to':'2026-07-31','zones':'1,5,9','count':'0-1,1-1'}, {'date_from':'2026-01-01','date_to':'2026-01-02','zones':'1,5','count':'0-0,1-0'}]
        report['filters_per_hitter']=len(scenarios)
        a,b=local.test_client(),demo.test_client()
        directory=b.get('/api/v1/hitters?season=2026&limit=1000').get_json()
        if directory['count']!=len(ids) or {x['mlbam_id'] for x in directory['hitters']}!=set(ids):raise ValueError('Public directory mismatch')
        if b.get('/api/v1/seasons').get_json()!= {'seasons':[2026]}:raise ValueError('Public season directory mismatch')
        if b.get('/api/v1/hitters?season=2025').get_json()['count']!=0:raise ValueError('Unexpected public 2025 registry')
        def endpoint(pid,route,params):
            url=f'/api/v1/hitters/{pid}/{route}?'+urlencode({'season':2026,**params})
            left,right=a.get(url),b.get(url)
            report['requests_compared']+=1
            if left.status_code!=200 or right.status_code!=200:
                report['failures'].append({'url':url,'local_status':left.status_code,'public_status':right.status_code});return
            l,r=left.get_json(),right.get_json()
            diff=compare(l,r)
            if diff:report['failures'].append({'url':url,'first_difference':diff})
        for rank,pid in enumerate(ids,1):
            print(f"Public parity {rank}/{len(ids)}: MLBAM {pid}",file=__import__("sys").stderr,flush=True)
            for route in ('profile','stats'):endpoint(pid,route,{})
            for hand in ('L','R'):endpoint(pid,'stats',{'pitcher_hand':hand})
            for params in scenarios:
                for route in ('analysis','visuals','swing-mechanics','decision-quality'):endpoint(pid,route,params)
            if report['failures']:
                # Fail early so a genuine defect is not buried in thousands of repeat failures.
                break
        # Selected-row exact equality was already established by the preparation tool.
        if sha256(source_path)!=before:raise ValueError('Original database bytes changed during audit')
        verified_manifest(stage)
        if report['failures'] or report['requests_compared']!=len(ids)*(4+4*len(scenarios)):
            raise ValueError('Endpoint parity failed')
        report.update({'status':'PUBLIC_HITTER_PARITY_PASS','source_database_sha256':before,'original_database_unchanged':True,'snapshot_manifest_sha256':sha256(stage/'manifest.json'),'scope':f'All {len(ids)} default profiles and sampled combined filters; no deployment or independent model refit.'})
        write_json(stage/'parity_report.json',report)
        with demo.app_context():
            db.session.remove();db.engine.dispose()
        stage.rename(output)
    except Exception as exc:
        report['error']=str(exc)
    finally:
        if demo is not None:
            with demo.app_context():
                db.session.remove();db.engine.dispose()
        with local.app_context():
            db.session.remove();db.engine.dispose()
        if stage.exists():shutil.rmtree(stage)
    write_json(report_path,report)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',default='instance/hitter_dashboard.sqlite3')
    parser.add_argument('--candidate',default='public_release_candidate')
    parser.add_argument('--output-dir',required=True)
    parser.add_argument('--report',required=True)
    args=parser.parse_args()
    result=audit(args.source,args.candidate,args.output_dir,args.report)
    print(json.dumps(result,indent=2,ensure_ascii=False))
    if result['status']!='PUBLIC_HITTER_PARITY_PASS':raise SystemExit(1)

if __name__=='__main__':main()
