"""Verify frozen contact ledger against original cached CSVs and raw SQLite rows; read-only."""
import argparse,hashlib,json,sqlite3
from datetime import date
from pathlib import Path
from collections import defaultdict
from app.services.contact_quality_reconciliation import load_snapshot,contact_view,KEYS,FIELDS
from tools.audit_contact_source_flags import parse
from app.services.traditional_scoring import correct_rows
from app.services.hitter_stats import compute


def compare_metrics(stats,expected):
    actual={'bbe':stats['counts']['bbe'],'bunts':stats['denominators']['bunt_bbe']}
    for m in ('avg_ev','avg_la','ev90','hard_hit_pct','barrel_pct','sweet_spot_pct'):
        actual[m]=stats['contact_quality'][m]['value']
    for m,k in [('hard_hit','hard_hit_pct'),('barrels','barrel_pct'),('sweet_count','sweet_spot_pct')]:actual[m]=stats['contact_quality'][k]['numerator']
    for m in ('ground_ball','line_drive','fly_ball','popup'):
        actual[m]=stats['batted_ball'][m+'_pct']['numerator'];actual[m+'_pct']=stats['batted_ball'][m+'_pct']['value']
    errors=[]
    for k,v in actual.items():
        e=expected[k];tol=.000500001 if k in ('avg_ev','avg_la','ev90') else .000000501 if k.endswith('_pct') else 0
        if (v is None)!=(e is None) or v is not None and abs(v-e)>tol:errors.append({'metric':k,'actual':v,'expected':e})
    return errors


def run(args):
    snapshot=load_snapshot();raw=args.report.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=snapshot['report_sha256']:raise ValueError('Original audit report hash mismatch')
    report=json.loads(raw);out={'status':'CONTACT_RECONCILIATION_PASS','seasons':{},'errors':[]}
    with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON')
        for y,s in snapshot['seasons'].items():
            print('Verifying '+y,flush=True);year=int(y);src={k:{} for k in ('bbe','bunt','sweet')}
            for f in s['sources']:
                p=args.source_dir/Path(f['file'].replace('\\','/')).name;b=p.read_bytes()
                if hashlib.sha256(b).hexdigest()!=f['sha256']:raise ValueError('CSV hash mismatch: '+str(p))
                rows=parse(b,year,date.fromisoformat(f['from']),date.fromisoformat(f['to']))
                if len(rows)!=f['rows'] or src[f['kind']].keys()&rows.keys():raise ValueError('Source count or duplicate: '+str(p))
                src[f['kind']].update(rows)
            if {k:len(v) for k,v in src.items()}!=s['source_counts'] or set(src['bunt'])!={tuple(k) for k in s['bunt_keys']} or set(src['sweet'])!={tuple(k) for k in s['sweet_keys']}:raise ValueError('Source membership mismatch '+y)
            if not set(src['bunt'])<=set(src['bbe']) or not set(src['sweet'])<=set(src['bbe']):raise ValueError('Source subset mismatch '+y)
            games={r[0] for r in db.execute('SELECT game_pk FROM games WHERE season=? AND game_type=\'R\'',(year,))}
            if games!=set(s['games']):raise ValueError('Game population mismatch '+y)
            q='SELECT '+','.join('p.'+f for f in KEYS+FIELDS+('description','events','is_bbe','pitch_type'))+" FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.season=? AND (p.is_bbe=1 OR p.description IN ('hit_into_play','hit_into_play_no_out','hit_into_play_score') OR (p.game_pk=778319 AND p.at_bat_number=6 AND p.pitch_number=3 AND p.batter_id=692225 AND p.pitcher_id=686752))"
            local=defaultdict(list);seen=set();errors=out['errors'];checked=0
            for row in db.execute(q,(year,)):
                r=dict(row);local[r['batter_id']].append(r);view=contact_view(r,year);k=tuple(r[f] for f in KEYS)
                if view is None:
                    if k in src['bbe']:errors.append({'season':year,'key':k,'error':'source BBE excluded'})
                    continue
                if k in seen:raise ValueError('Duplicate local key')
                seen.add(k);a=src['bbe'].get(k)
                if a is None or any(view.get(f)!=a[f] for f in FIELDS) or view['_contact_bunt']!=(k in src['bunt']) or view['_contact_sweet']!=(k in src['sweet']):errors.append({'season':year,'key':k,'error':'view source mismatch'})
                checked+=1
            if seen!=set(src['bbe']):errors.append({'season':year,'missing_source_keys':len(set(src['bbe'])-seen),'extra_local_keys':len(seen-set(src['bbe']))})
            records=report['seasons'][y]['records'];ids={r[0] for r in db.execute('SELECT mlb_id FROM hitter_seasons WHERE season=?',(year,))}
            if ids!={r['id'] for r in records}:raise ValueError('Registry mismatch '+y)
            for r in records:
                pid=r['id']
                # Compare production metrics to an independent event replay from the original report.
                for e in compare_metrics(compute(correct_rows(local[pid],year),season=year),r['fresh']):errors.append({'season':year,'id':pid,**e})
            out['seasons'][y]={'profiles':len(records),'source_files_verified':len(s['sources']),'bbe_keys_verified':checked,'source_counts':s['source_counts']}
    if out['errors']:out['status']='CONTACT_RECONCILIATION_FAIL'
    args.output.write_text(json.dumps(out,indent=2)+'\n',encoding='utf-8');print(json.dumps({**out,'errors':out['errors'][:20]},indent=2));return bool(out['errors'])

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--report',type=Path,default=Path('contact_source_flags_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/contact_source_flags'));p.add_argument('--output',type=Path,default=Path('contact_reconciliation_final.json'));a=p.parse_args()
    if a.output.resolve() in (a.database.resolve(),a.report.resolve()):raise ValueError('Output must be separate')
    raise SystemExit(run(a))
