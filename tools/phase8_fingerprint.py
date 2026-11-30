"""Read-only deterministic logical database and frozen-asset fingerprint for local rehearsal.
Compare saved reports offline. Never connects to a second database or deploys anything.
"""
from __future__ import annotations
import argparse, hashlib, json, math
from datetime import date, datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

REFERENCE_FILES = (
    'data/reference/traditional_scoring_reconciliation.json',
    'data/reference/contact_quality_reconciliation.json.gz',
    'data/reference/fangraphs_guts_2025_2026.csv',
)
REQUIRED_RUNTIME_ASSETS = (*REFERENCE_FILES,
    'app/research_data/phase7_scores.json',
    'app/research_data/savant_expected_seasons.json',
    'app/research_data/savant_bat_tracking_seasons.json',
    'app/research_data/savant_advanced_swing_seasons.json',
)

def validate_runtime_assets(assets):
    missing = [k for k in REQUIRED_RUNTIME_ASSETS if not assets.get(k, {}).get('sha256')]
    if missing:
        raise ValueError('Missing required runtime assets: ' + ', '.join(missing))

def compare_prior(prior, current):
    """Require all old tables/assets unchanged; explicitly list newly added assets."""
    if prior.get('schema_version') != 1 or current.get('schema_version') != 1:
        raise ValueError('Unsupported fingerprint schema')
    validate_runtime_assets(current['assets'])
    differences = []
    for key in sorted(set(prior['tables']) | set(current['tables'])):
        if prior['tables'].get(key) != current['tables'].get(key):
            differences.append('tables/' + key)
    for key, value in prior['assets'].items():
        if current['assets'].get(key) != value:
            differences.append('assets/' + key)
    return {'status': 'FINAL_PRIOR_FINGERPRINT_PASS' if not differences else 'FINAL_PRIOR_FINGERPRINT_FAIL',
            'differences': differences, 'added_assets': sorted(set(current['assets']) - set(prior['assets'])),
            'scope': 'Exact old table digests and old asset hashes; newly added files listed separately.'}

def canonical(x):
    if isinstance(x, (datetime,date)):return x.isoformat()
    if isinstance(x,float):
        if not math.isfinite(x):raise ValueError('Non-finite database value')
        return 0.0 if x==0 else x
    if isinstance(x,dict):return {str(k):canonical(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)):return [canonical(v) for v in x]
    return x

def digest_rows(rows):
    h=hashlib.sha256(); n=0
    for row in rows:
        line=json.dumps(canonical(list(row)),sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
        h.update(line.encode('utf8')+b'\n'); n+=1
    return {'rows':n,'sha256':h.hexdigest()}

def file_hash(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()

def capture():
    from sqlalchemy import select, inspect
    from app import create_app
    from app.extensions import db
    from app.models import Player, Game, Pitch, HitterSeason, FanGraphsSeason
    tables={}; schema={}; plans={}
    with create_app().app_context():
        dialect=db.engine.dialect.name; inspector=inspect(db.engine)
        for model in (Player,Game,Pitch,HitterSeason,FanGraphsSeason):
            t=model.__table__; cols=[c for c in t.columns if c.name!='imported_at']
            # Full logical statistical columns; omit only FG import timestamp (operational metadata).
            stmt=select(*cols).order_by(*t.primary_key.columns).execution_options(yield_per=5000)
            tables[t.name]={'columns':[c.name for c in cols],**digest_rows(db.session.execute(stmt))}
            schema[t.name]={'columns':[c['name'] for c in inspector.get_columns(t.name)],'indexes':inspector.get_indexes(t.name)}
        # Representative single-hitter query plan; no ANALYZE execution and no writes.
        from sqlalchemy import text
        q='SELECT p.pitch_id FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=592450 AND g.season=2026 ORDER BY p.game_pk,p.at_bat_number,p.pitch_number'
        if dialect in ('sqlite','postgresql'):
            prefix='EXPLAIN QUERY PLAN ' if dialect=='sqlite' else 'EXPLAIN '
            plans['judge_2026_pitch_scan']=[list(r) for r in db.session.execute(text(prefix+q))]
    assets={}
    for d in ('app/contact_explorer','app/projection_lab','app/research_data','data/swing_plus'):
        folder=ROOT/d
        if not folder.is_dir():assets[d]={'missing':True};continue
        for p in sorted(folder.rglob('*')):
            if p.is_file() and '__pycache__' not in p.parts and p.suffix not in ('.pyc',):assets[p.relative_to(ROOT).as_posix()]={'bytes':p.stat().st_size,'sha256':file_hash(p)}
    for name in REFERENCE_FILES:
        p=ROOT/name
        if p.is_file():assets[name]={'bytes':p.stat().st_size,'sha256':file_hash(p)}
    validate_runtime_assets(assets)
    return {'schema_version':1,'dialect':dialect,'tables':tables,'assets':assets,'schema_inventory':schema,'query_plans':plans,'limitations':'Logical exact values, not a database backup. No credentials included. Ingestion logs and FG imported_at excluded; no public target checked.'}

def compare(a,b):
    if a.get('schema_version')!=1 or b.get('schema_version')!=1:raise ValueError('Unsupported fingerprint schema')
    differences=[]
    for section in ('tables','assets'):
        for key in sorted(set(a[section])|set(b[section])):
            if a[section].get(key)!=b[section].get(key):differences.append(f'{section}/{key}')
    return {'status':'PHASE8_FINGERPRINT_MATCH' if not differences else 'PHASE8_FINGERPRINT_MISMATCH','differences':differences,'scope':'Compared logical table digests and asset bytes; not live public parity.'}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,default=Path('phase8_local_fingerprint.json'));p.add_argument('--compare',nargs=2,type=Path);a=p.parse_args()
    r=compare(*(json.loads(f.read_text(encoding='utf8')) for f in a.compare)) if a.compare else capture()
    a.output.write_text(json.dumps(r,indent=2,allow_nan=False)+'\n',encoding='utf8')
    print(json.dumps(r if a.compare else {'status':'PHASE8_LOCAL_FINGERPRINT_CAPTURED','tables':{k:v['rows'] for k,v in r['tables'].items()},'asset_entries':len(r['assets']),'query_plans':r['query_plans'],'report':str(a.output)},indent=2));raise SystemExit(bool(r.get('differences')))
if __name__=='__main__':main()
