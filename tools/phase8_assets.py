"""Read-only frozen source audit. No imports of Flask; no model training."""
from __future__ import annotations
import argparse,json,statistics
from pathlib import Path
from tools.phase8_fingerprint import file_hash
ROOT=Path(__file__).resolve().parents[1]

def run():
    checks={}; detail={}
    contact=ROOT/'app/contact_explorer'; projection=ROOT/'app/projection_lab'
    for name,folder,manifest,field in [('contact',contact,'PHASE4_FROZEN_SOURCE.json','files'),('projection',projection,'integration_manifest.json','source_sha256')]:
        m=json.loads((folder/manifest).read_text(encoding='utf8'))
        files=m[field];bad=[]
        for f,expected in files.items():
            expected=expected['sha256'] if isinstance(expected,dict) else expected
            p=folder/f
            if not p.is_file():bad.append(f);continue
            actual=file_hash(p)
            if actual!=expected:bad.append(f)
        checks[name]=not bad;detail[name]={'files':len(files),'mismatches':bad}
    snap=ROOT/'app/research_data/phase7_scores.json'
    if snap.is_file():
        obj=json.loads(snap.read_text(encoding='utf8'));v=obj['verification'];models=obj['models'];pins=json.loads((ROOT/'docs/PHASE7_SCORE_EXPORT_SOURCE_AUDIT.json').read_text(encoding='utf8'))['sources'];
        checks['phase7_certification']=all(v.get(k) is True for k in ('export_aggregation','respected_pitch_replay','database_key_check')) and v.get('source_hashes')==pins and v.get('database_reconciliation',{}).get('unexpected_respected_zone_disagreements')==0
        count={k:{y:sum(bool(r['qualified']) for r in rows.values()) for y,rows in board.items()} for k,board in models.items()}
        checks['phase7_qualification']=count=={'decision_plus':{'2026':441},'respected_plus':{'2025':489,'2026':494}}
        vals=[r['score'] for r in models['decision_plus']['2026'].values() if r['qualified']];mu=statistics.mean(vals);sd=statistics.pstdev(vals);idx=[100+10*(x-mu)/sd for x in vals]
        checks['decision_index_scale']=abs(statistics.mean(idx)-100)<1e-9 and abs(statistics.pstdev(idx)-10)<1e-9
        detail['phase7']={'qualified':count,'sha256':file_hash(snap),'decision_raw_center':mu,'decision_raw_sd':sd,'decision_model_replayed':v.get('decision_frozen_model_replayed',False),'scope':'Retrospective export; no independent model replay or refit.'}
    else:checks['phase7_certification']=False;detail['phase7']='Snapshot missing'
    from tools.verify_phase5_swing_bundle_offline import run as swing
    try:detail['swing']=swing();checks['swing']=True
    except Exception as e:checks['swing']=False;detail['swing']=type(e).__name__+': '+str(e)[:200]
    return {'status':'PHASE8_ASSETS_PASS' if all(checks.values()) else 'PHASE8_ASSETS_FAIL','checks':checks,'detail':detail}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,default=Path('phase8_assets.json'));a=p.parse_args();r=run();a.output.write_text(json.dumps(r,indent=2,allow_nan=False)+'\n',encoding='utf8');print(json.dumps(r,indent=2));raise SystemExit(r['status']!='PHASE8_ASSETS_PASS')
if __name__=='__main__':main()
