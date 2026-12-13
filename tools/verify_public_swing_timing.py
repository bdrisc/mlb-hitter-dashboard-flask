"""Compare actual private/public Flask JSON responses; keep expected hashes outside the repo."""
import argparse, hashlib, json, os, sys
from pathlib import Path
from urllib.parse import urlencode


def check(ok,msg):
    if not ok:raise RuntimeError(str(msg))
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def write(p,x):p.write_text(json.dumps(x,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def hash_json(v):return hashlib.sha256(json.dumps(v,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
BASE=[{}, {'group_by':'types'}, {'group_by':'velocity'}, {'pitcher_hand':'R'}, {'batter_side':'L'}, {'count':'0-2,1-2,2-2,3-2','zones':'1,5,13'}]

def run(mode,root,snapshot,evidence):
    root=root.resolve(strict=True);snapshot=snapshot.resolve(strict=True);evidence=evidence.resolve();check(root not in evidence.parents and snapshot not in evidence.parents,'Evidence must be outside repository and snapshot')
    sys.path.insert(0,str(root));os.chdir(root)
    from app import create_app
    ids=[int(p['mlbam_id']) for p in read(snapshot/'manifest.json')['cohort']]
    check(len(ids)==len(set(ids))==100,'Invalid public cohort')
    config={'APP_ENV':'development','PUBLIC_HITTER_SNAPSHOT_DIR':str(snapshot) if mode=='public' else '', 'SQLALCHEMY_DATABASE_URI':'sqlite:///'+(root/'instance/hitter_dashboard.sqlite3').as_posix(),'TESTING':True,'SECRET_KEY':'local-audit-only'}
    if mode=='private':os.environ['PRIVATE_SWING_TIMING_ENABLED']='1'
    app=create_app(config);client=app.test_client();endpoint='private-swing-timing' if mode=='private' else 'swing-timing'
    def get(pid,path,params):
        url=f'/api/v1/hitters/{pid}/{path}?'+urlencode({'season':2026,**params})
        r=client.get(url);check(r.status_code==200,(url,r.status_code,r.get_json()));return r.get_json()
    def reconcile(pid,params,t):
        a=get(pid,'analysis',params);v=get(pid,'visuals',params)
        check((t['base_pitches'],t['selected_pitches'])==(a['base_pitches'],a['selected_pitches']),(pid,params,'native analysis sample'))
        check({k:g['pitches'] for k,g in t['groups'].items()}=={g['key']:g['pitches'] for g in a['groups']},(pid,params,'native groups'))
        check(v['sample']['pitch_rows']==t['selected_pitches'] and set(t['location_cells'])=={str(c['zone']) for c in v['location']['zone_grid']['cells']},(pid,params,'native visuals'))
    if mode=='private':
        # Add combined filters and real focus-group keys on five cohort members.
        plan=[]
        for i,pid in enumerate(ids):
            plan.extend({'id':pid,'params':p,'extra':False} for p in BASE)
            if i<5:
                a=get(pid,'analysis',{});extra=[{'home_away':'home'}, {'date_from':'2026-06-01','date_to':'2026-07-01'}, {'pitcher_hand':'L','zones':'1,5,13','home_away':'away','group_by':'velocity'}, {'count':'0-0,1-1','batter_side':'R'}]
                if a['available_teams']:extra.append({'team':a['available_teams'][0]})
                if a['available_opponents']:extra.append({'opponent':a['available_opponents'][0]})
                for grouping in ('families','types','velocity'):
                    g=get(pid,'analysis',{'group_by':grouping})['groups']
                    if g:extra.append({'group_by':grouping,'bucket':g[0]['key']})
                plan.extend({'id':pid,'params':p,'extra':True} for p in extra)
        full=0
        for i,c in enumerate(plan):
            t=get(c['id'],endpoint,c['params']);c['sha256']=hash_json(t)
            if not c['params']:
                p=read(root/'instance/private_swing_timing/2026'/f"{c['id']}.json")
                for k in ('overall','distribution','two_strike','benchmark'):check(t[k]==p[k],(c['id'],k,'full season profile mismatch'))
                full+=1
            if (i+1)%100==0:print(f'Private API: {i+1}/{len(plan)}',flush=True)
        check(full==100,'Incomplete full season baseline')
        write(evidence,{'status':'PRIVATE_TIMING_EXPECTED_PASS','snapshot_manifest_sha256':sha(snapshot/'manifest.json'),'full_season_profiles_matched':full,'cases':plan})
        return
    exp=read(evidence);check(exp['status']=='PRIVATE_TIMING_EXPECTED_PASS' and exp['snapshot_manifest_sha256']==sha(snapshot/'manifest.json'),'Private evidence mismatch')
    plan=exp['cases'];base=[c for c in plan if not c['extra']];check(len(base)==600 and all([c['params'] for c in base if c['id']==pid]==BASE for pid in ids),'Incomplete baseline matrix')
    checks=0
    for i,c in enumerate(plan):
        t=get(c['id'],endpoint,c['params']);check(hash_json(t)==c['sha256'],(c['id'],c['params'],'public/private metric mismatch'))
        if c['id'] in ids[:5] and (c['extra'] or not c['params'] or c['params'].get('group_by')):
            reconcile(c['id'],c['params'],t);checks+=1
        if (i+1)%100==0:print(f'Public API: {i+1}/{len(plan)}',flush=True)
    # Public does not inherit the preview route or expose non-cohort IDs/2025.
    out=next(i for i in range(1,1000000) if i not in ids)
    for url in [f'/api/v1/hitters/{out}/swing-timing?season=2026',f'/api/v1/hitters/{ids[0]}/swing-timing?season=2025',f'/api/v1/hitters/{ids[0]}/private-swing-timing?season=2026']:
        check(client.get(url).status_code==404,('scope failure',url))
    # Public access must not depend on loopback.
    url=f'/api/v1/hitters/{ids[0]}/swing-timing?season=2026';r=client.get(url,environ_base={'REMOTE_ADDR':'192.0.2.1'});check(r.status_code==200 and hash_json(r.get_json())==base[0]['sha256'],'Public remote request failed')
    page=client.get('/hitter-dashboard');check(page.status_code==200 and b'Combined Depth' in page.data and b'Mdn Contact Depth' in page.data and b'Swing Timing &amp; Two Strike Approach' in page.data,'Public HTML integration missing')
    report={'status':'PUBLIC_TIMING_PARITY_PASS','failures':[],'hitters':100,'baseline_pairs':600,'additional_pairs':len(plan)-600,'requests_compared':len(plan),'full_season_profiles_matched':exp['full_season_profiles_matched'],'native_sample_checks':checks,'out_of_scope_checks':'PASS','timing_manifest_sha256':sha(snapshot/'swing_timing_manifest.json'),'snapshot_manifest_sha256':sha(snapshot/'manifest.json')}
    seal=snapshot/'swing_timing_parity.json';write(seal,report)
    try:
        prod=create_app({**config,'APP_ENV':'production'});check(prod.test_client().get(url).status_code==200,'Production-mode timing smoke failed')
    except BaseException:
        seal.unlink(missing_ok=True);raise
    print(json.dumps(report,indent=2),flush=True)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--mode',choices=('private','public'),required=True);p.add_argument('--root',type=Path,required=True);p.add_argument('--snapshot',type=Path,required=True);p.add_argument('--evidence',type=Path,required=True);a=p.parse_args();run(a.mode,a.root,a.snapshot,a.evidence)
