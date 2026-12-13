"""Bounded hosted timing audit against the sealed production snapshot."""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from urllib.error import HTTPError
from tools.verify_public_swing_timing import BASE, hash_json

ROOT = Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    out=a.output.resolve()
    os.chdir(ROOT)
    sys.path.insert(0,str(ROOT))
    snapshot=ROOT/'public_release_verified'
    manifest=json.loads((snapshot/'manifest.json').read_text())
    ids=[int(x['mlbam_id']) for x in manifest['cohort']]
    assert len(ids)==len(set(ids))==100
    from app import create_app
    app=create_app({'APP_ENV':'production','PUBLIC_HITTER_SNAPSHOT_DIR':str(snapshot),
                    'SECRET_KEY':'hosted-audit-local-only','TESTING':True})
    client=app.test_client()
    base='https://mlb-hitter-dashboard-flask.onrender.com'
    def local(pid,endpoint,params):
        path=f'/api/v1/hitters/{pid}/{endpoint}?'+urlencode({'season':2026,**params})
        r=client.get(path)
        assert r.status_code==200,(path,r.status_code)
        return path,r.get_json()
    cases=[(pid,{}) for pid in ids]
    for i in (0,20,40,60,80,99):
        cases.extend((ids[i],x) for x in BASE[1:])
    for pid in ids[:5]:
        _,a=local(pid,'analysis',{})
        extra=[{'home_away':'home'},{'date_from':'2026-06-01','date_to':'2026-07-01'},
               {'pitcher_hand':'L','zones':'1,5,13','home_away':'away','group_by':'velocity'},
               {'count':'0-0,1-1','batter_side':'R'}]
        if a['available_teams']:extra.append({'team':a['available_teams'][0]})
        if a['available_opponents']:extra.append({'opponent':a['available_opponents'][0]})
        for mode in ('families','types','velocity'):
            _,g=local(pid,'analysis',{'group_by':mode})
            if g['groups']:extra.append({'group_by':mode,'bucket':g['groups'][0]['key']})
        cases.extend((pid,x) for x in extra)
    report={'status':'RUNNING','hitters':100,'requests_planned':len(cases),'matched':0,'failures':[],
            'timing_manifest_sha256':hashlib.sha256((snapshot/'swing_timing_manifest.json').read_bytes()).hexdigest()}
    try:
        with urlopen(base+'/hitter-dashboard',timeout=90) as r: page=r.read()
        assert all(x in page for x in (b'Mdn Contact Depth',b'Combined Depth',b'Swing Timing &amp; Two Strike Approach'))
        report['html']='PASS'
        for pid,params in cases:
            path,expected=local(pid,'swing-timing',params)
            with urlopen(base+path,timeout=60) as r: actual=json.load(r)
            assert hash_json(actual)==hash_json(expected),(pid,params,'hosted mismatch')
            report['matched']+=1
            if report['matched']%25==0:print(f"Hosted matched {report['matched']}/{len(cases)}",flush=True)
        for path in (f'/api/v1/hitters/{ids[0]}/swing-timing?season=2025',
                     f'/api/v1/hitters/{ids[0]}/private-swing-timing?season=2026',
                     '/api/v1/hitters/1/swing-timing?season=2026'):
            try:
                with urlopen(base+path,timeout=30):raise AssertionError(('unexpected access',path))
            except HTTPError as e:assert e.code==404,(path,e.code)
        report['scope']='PASS'
        report['status']='PASS_HOSTED_SWING_TIMING'
    except Exception as e:
        report['status']='FAIL';report['failures'].append(str(e));raise
    finally:
        out.parent.mkdir(parents=True,exist_ok=True)
        out.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report,indent=2),flush=True)

if __name__=='__main__':main()
