"""Pass 3 follow-up: read-only tests of contact eligibility, not production formulas."""
from __future__ import annotations
import argparse, csv, gzip, io, json, math, re, sqlite3, statistics, zipfile
from collections import Counter, defaultdict
from pathlib import Path
from tools.audit_contact_quality import FIELDS, EXPECTED, valid, div, mean, summary
from app.services.traditional_scoring import correct_rows

BUNT=re.compile(r'\bbunt(?:s|ed|ing)?\b',re.I)
BUNT_EVENT={'sac_bunt','sac_bunt_double_play'}
BBE_DESC={'hit_into_play','hit_into_play_no_out','hit_into_play_score'}
KEYS=('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')
METRICS=('avg_ev','avg_la','ev90','hard_hit_pct','barrel_pct','sweet_spot_pct','bbe','hard_hit','barrels','ground_ball','line_drive','fly_ball','popup','ground_ball_pct','line_drive_pct','fly_ball_pct','popup_pct')
TYPES=('ground_ball','line_drive','fly_ball','popup')

def key(r):return tuple(int(r[k]) for k in KEYS)
def is_bbe(r):return bool(r.get('is_bbe')) or str(r.get('description') or '').lower() in BBE_DESC

def scan_csv(f, wanted, texts, conflicts, meta):
    rd=csv.DictReader(f); cols=set(rd.fieldnames or [])
    if not {'game_pk','at_bat_number','pitch_number','batter','pitcher','des'}<=cols:return
    meta['csv_members']+=1
    for row in rd:
        try:k=tuple(int(float(row[c])) for c in ('game_pk','at_bat_number','pitch_number','batter','pitcher'))
        except (TypeError,ValueError):continue
        if k not in wanted:continue
        # Only use actual in-play source records; overlapping cached chunks may disagree.
        if str(row.get('description','')).lower() not in BBE_DESC:continue
        des=(row.get('des') or '').strip()
        if not des:continue
        label=bool(BUNT.search(des)) or str(row.get('events') or '').lower() in BUNT_EVENT
        if k in texts and texts[k]!=label:conflicts.add(k)
        else:texts[k]=label

def scan_sources(paths,wanted):
    texts={}; conflicts=set(); meta=Counter(); errors=[]
    for p in sorted(set(paths)):
        try:
            if p.suffix.lower()=='.zip':
                with zipfile.ZipFile(p) as z:
                    for n in z.namelist():
                        if n.lower().endswith('.csv'):
                            with z.open(n) as f:scan_csv(io.TextIOWrapper(f,encoding='utf-8-sig',errors='strict',newline=''),wanted,texts,conflicts,meta)
            elif p.name.lower().endswith('.csv.gz'):
                with gzip.open(p,'rt',encoding='utf-8-sig',newline='') as f:scan_csv(f,wanted,texts,conflicts,meta)
            elif p.suffix.lower()=='.csv':
                with p.open(encoding='utf-8-sig',newline='') as f:scan_csv(f,wanted,texts,conflicts,meta)
            else:continue
            meta['files_read']+=1
        except Exception as e:errors.append({'path':str(p),'error':str(e)})
    for k in conflicts:texts.pop(k,None)
    return texts,{'files_read':meta['files_read'],'csv_members':meta['csv_members'],'matched_bbe_descriptions':len(texts),'conflicting_keys':len(conflicts),'errors':errors}

def metrics(rows, lo=8, hi=32, include_lo=True, include_hi=True, denominator='measured'):
    ev=[];la=[];q=Counter();types=Counter()
    for r in rows:
        e=valid(r.get('launch_speed'),0,130);a=valid(r.get('launch_angle'),-90,90)
        if e is not None and e>0:ev.append(e)
        if a is not None:la.append(a)
        if r.get('launch_speed_angle') in (1,2,3,4,5,6):q[r['launch_speed_angle']]+=1
        if r.get('bb_type') in TYPES:types[r['bb_type']]+=1
    n=len(rows); hard=sum(e>=95 for e in ev); sweet=sum((a>=lo if include_lo else a>lo) and (a<=hi if include_hi else a<hi) for a in la)
    return {'bbe':n,'avg_ev':mean(ev),'avg_la':mean(la),'ev90':statistics.quantiles(ev,n=10,method='inclusive')[8] if len(ev)>1 else ev[0] if ev else None,'hard_hit':hard,'barrels':q[6], 'hard_hit_pct':div(hard,n if denominator=='all' else len(ev)), 'barrel_pct':div(q[6],n if denominator=='all' else sum(q.values())),'sweet_spot_pct':div(sweet,n if denominator=='all' else len(la)),**{t:types[t] for t in TYPES},**{t+'_pct':div(types[t],sum(types.values())) for t in TYPES}}

def variants(rows,texts):
    no_sac=[r for r in rows if (r.get('events') or '') not in BUNT_EVENT]
    no_ci=[r for r in rows if (r.get('events') or '')!='catcher_interf']
    base={'all_measured':metrics(rows),'all_bbe_rates':metrics(rows,denominator='all'),'exclude_sac_bunt':metrics(no_sac),'exclude_catcher_interference':metrics(no_ci),'exclude_both':metrics([r for r in no_sac if (r.get('events') or '')!='catcher_interf'])}
    # Boundary experiments diagnostic; do not infer a hidden measurement by tuning.
    for label,l,h in [('strict_both',False,False),('exclude_8',False,True),('exclude_32',True,False)]:
        base['sweet_'+label]=metrics(rows,include_lo=l,include_hi=h)
        base['sweet_'+label+'_all_bbe']=metrics(rows,include_lo=l,include_hi=h,denominator='all')
    for threshold in (20,30,40,50,60):
        # Separate sensitivity of sample inclusion: not an assertion that low EV means bunt.
        base[f'ev_floor_{threshold}_sensitivity']=metrics([r for r in rows if (valid(r.get('launch_speed'),0,130) or 0)>=threshold])
    matched=sum(key(r) in texts for r in rows)
    if rows and matched==len(rows):
        nonbunt=[r for r in rows if not texts[key(r)] and (r.get('events') or '') not in BUNT_EVENT]
        base['text_nonbunt_measured']=metrics(nonbunt)
        base['text_nonbunt_all_bbe']=metrics(nonbunt,denominator='all')
        base['text_nonbunt_sweet_strict']=metrics(nonbunt,include_lo=False,include_hi=False)
    return base,matched

def compact_summary(records):
    # Always report paired n; text variants use the same fully covered cohort for baseline.
    out={}
    for group,rr in [('all',records),('100_plus_bbe',[r for r in records if r['installed']['bbe']>=100]),('text_complete_100_plus',[r for r in records if r['installed']['bbe']>=100 and 'text_nonbunt_measured' in r['variants']])]:
        out[group]={}
        for kind in ('statcast','custom'):
            out[group][kind]={}
            for v in sorted({k for r in rr for k in r['variants']}):
                subset=[r for r in rr if v in r['variants']]
                out[group][kind][v]={k:summary(subset,kind,v,k) for k in METRICS}
    return out

def run(args):
    if args.output.resolve() in (args.database.resolve(),args.previous.resolve()):raise ValueError('Output must be separate')
    prev=json.loads(args.previous.read_text(encoding='utf-8'))
    if prev['status']!='CONTACT_QUALITY_AUDIT_COMPLETE' or prev['internal_failures']:raise ValueError('Need completed baseline audit')
    records={}; wanted=set(); files=set(); rows_by={}
    with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        if conn.execute("SELECT COUNT(*) FROM games WHERE game_type IS NULL OR game_type!='R'").fetchone()[0]:raise ValueError('Nonregular games present')
        for year in (2025,2026):
            s=prev['seasons'][str(year)];registry=conn.execute('SELECT mlb_id FROM hitter_seasons WHERE season=?',(year,)).fetchall();ids={r[0] for r in registry}
            coverage=(conn.execute('SELECT COUNT(*) FROM games WHERE season=?',(year,)).fetchone()[0],len(ids),conn.execute('SELECT COUNT(*) FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=?',(year,)).fetchone()[0])
            if coverage!=EXPECTED[year] or ids!={r['id'] for r in s['records']}:raise ValueError(f'Baseline coverage mismatch {year}: {coverage}')
            rows=conn.execute('SELECT '+','.join('p.'+f for f in FIELDS)+' FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=? AND (p.is_bbe=1 OR p.description IN (\'hit_into_play\',\'hit_into_play_no_out\',\'hit_into_play_score\'))',(year,))
            by=defaultdict(list)
            for r in correct_rows([dict(r) for r in rows],year):by[r['batter_id']].append(r);wanted.add(key(r))
            rows_by[year]=by
        # Discover source files recorded at ingestion, but do not require them.
        try:
            for (f,) in conn.execute('SELECT DISTINCT source_file FROM ingestion_runs'):
                p=Path(f)
                if p.is_file() and (p.suffix.lower() in ('.zip','.csv') or p.name.lower().endswith('.csv.gz')):files.add(p.resolve())
        except sqlite3.OperationalError:pass
    for root in args.cache_root:
        if not root.exists():raise FileNotFoundError(root)
        if root.is_file():files.add(root.resolve())
        else:files.update(p.resolve() for p in root.rglob('*') if p.is_file() and (p.suffix.lower() in ('.csv','.zip') or p.name.lower().endswith('.csv.gz')))
    print(f'Inspecting {len(wanted)} BBE keys and {len(files)} accessible source files',flush=True)
    texts,meta=scan_sources(files,wanted)
    report={'status':'CONTACT_ELIGIBILITY_DIAGNOSTIC_COMPLETE','scope':'Read-only. Candidate formulas diagnostic only. Text bunt identification requires full profile coverage of matched in-play source descriptions; text is not an official eligibility flag. No DB or model changes.','source_text':meta,'seasons':{}}
    for year,by in rows_by.items():
        rr=[]; diag=Counter(); discrep=[]
        for r in prev['seasons'][str(year)]['records']:
            rows=by.get(r['id'],[]);vs,matched=variants(rows,texts);b=vs['all_measured']
            if b['bbe']!=r['installed']['bbe'] or any((b[k] is None)!=(r['installed'][k] is None) or (b[k] is not None and abs(b[k]-r['installed'][k])>.000501) for k in ('avg_ev','avg_la','ev90')):raise ValueError(f'Baseline replay mismatch {year}/{r["id"]}')
            diag.update({'bbe':len(rows),'text_matched':matched,'sac_bunts':sum((a.get('events') or '') in BUNT_EVENT for a in rows),'catcher_interference_bbe':sum(a.get('events')=='catcher_interf' for a in rows),'angle_8':sum(a.get('launch_angle')==8 for a in rows),'angle_32':sum(a.get('launch_angle')==32 for a in rows),'explicit_text_bunts':sum(texts.get(key(a),False) for a in rows),'text_complete_positive_bbe_profiles':int(bool(rows) and matched==len(rows))})
            differences={}
            for kind,keys in [('statcast',('bbe','hard_hit','barrels')),('custom',('bbe',*TYPES))]:
                pub=r['published'].get(kind) or {}; ds={k:b[k]-pub[k] for k in keys if pub.get(k) is not None and b[k]!=pub[k]}
                if ds:differences[kind]=ds
            if differences:
                discrep.append({'id':r['id'],'name':r['name'],'differences':differences,'candidate_rows':[a for a in rows if a.get('bb_type') not in TYPES or a.get('launch_speed') is None or a.get('launch_angle') is None or a.get('events')=='catcher_interf' or a.get('launch_speed_angle') not in (1,2,3,4,5,6)]})
            rr.append({'id':r['id'],'name':r['name'],'published':r['published'],'installed':r['installed'],'variants':vs,'text_matched':matched})
        groups=compact_summary(rr); report['seasons'][year]={'diagnostics':dict(diag),'count_discrepancy_profiles':len(discrep),'count_discrepancies':discrep,'groups':groups,'records':rr}
        print(f'{year}: {len(rr)} profiles, {len(discrep)} with count discrepancies',flush=True)
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({'status':report['status'],'source_text':meta,'seasons':{y:{'diagnostics':s['diagnostics'],'count_discrepancy_profiles':s['count_discrepancy_profiles'],'candidate_mae':{g:{k:{v:{m:round(d['mae'],7) if d['mae'] is not None else None for m,d in mm.items() if m in ('avg_ev','avg_la','sweet_spot_pct','hard_hit_pct','barrel_pct','bbe')} for v,mm in vv.items()} for k,vv in s['groups'][g].items()} for g in ('100_plus_bbe','text_complete_100_plus')}} for y,s in report['seasons'].items()},'report':str(args.output)},indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--previous',type=Path,default=Path('contact_quality_audit.json'));p.add_argument('--output',type=Path,default=Path('contact_eligibility_audit.json'));p.add_argument('--cache-root',type=Path,action='append',default=[],help='Optional original Statcast CSV directory or ZIP; may repeat')
    run(p.parse_args())
if __name__=='__main__':main()
