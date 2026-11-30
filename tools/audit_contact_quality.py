"""Pass 3: read-only league-wide contact-quality and batted-ball audit."""
from __future__ import annotations
import argparse, csv, hashlib, io, json, math, sqlite3, statistics
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from app.services.hitter_stats import compute
from app.services.traditional_scoring import correct_rows

YEARS=(2025,2026)
EXPECTED={2025:(2430,673,712528),2026:(2429,662,716792)}
FIELDS=('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id','description','events','pitch_type','is_bbe','bb_type','launch_speed','launch_angle','launch_speed_angle')
TYPES=('ground_ball','line_drive','fly_ball','popup')
RATE_KEYS=('hard_hit_pct','barrel_pct','sweet_spot_pct')+tuple(t+'_pct' for t in TYPES)
BASE={'avg_ev':('avg_hit_speed','exit_velocity_avg'),'avg_la':('avg_hit_angle','launch_angle_avg'),'hard_hit_pct':('ev95percent','hard_hit_percent'),'barrel_pct':('brl_percent','barrel_batted_rate'),'sweet_spot_pct':('anglesweetspotpercent','sweet_spot_percent'),'bbe':('attempts','batted_ball','batted_balls'),'hard_hit':('ev95plus','hard_hit'),'barrels':('barrels',),'ev90':('ev90','exit_velocity_90','exit_velocity_90th_percentile')}
for t,c in zip(TYPES,('groundballs','linedrives','flyballs','popups')):
    BASE[t+'_pct']=(c+'_percent',);BASE[t]=(c,)
SELECTIONS='pa,batted_ball,exit_velocity_avg,launch_angle_avg,sweet_spot_percent,barrel_batted_rate,hard_hit_percent,barrels,groundballs_percent,linedrives_percent,flyballs_percent,popups_percent,groundballs,linedrives,flyballs,popups'

def url(year,kind):
    if kind=='statcast':return 'https://baseballsavant.mlb.com/statcast_leaderboard?'+urlencode(dict(year=year,type='batter',min=1,csv='true'))
    return 'https://baseballsavant.mlb.com/leaderboard/custom?'+urlencode(dict(year=year,type='batter',filter='',min=1,selections=SELECTIONS,chart='false',x='pa',y='pa',r='no',chartType='beeswarm',sort='pa',sortDir='desc',csv='true'))

def num(v):
    if v is None or str(v).strip() in ('','-','--','---','.---','N/A','null','NaN'):return None
    f=float(str(v).strip().rstrip('%'))
    if not math.isfinite(f):raise ValueError('Nonfinite numeric value')
    return f

def parse(raw,year):
    rdr=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')));cols=rdr.fieldnames or []
    idcol=next((c for c in ('player_id','id','mlbam_id') if c in cols),None)
    if not idcol:raise ValueError(f'Missing player ID: {cols}')
    mapping={k:next((c for c in aliases if c in cols),None) for k,aliases in BASE.items()}
    data={}
    for row in rdr:
        if not row.get(idcol):continue
        if row.get('year') not in (None,'',str(year)) or row.get('season') not in (None,'',str(year)):raise ValueError('Wrong source season')
        pid=int(row[idcol]);v={}
        if pid in data:raise ValueError(f'Duplicate ID {pid}')
        for k,c in mapping.items():
            a=num(row.get(c)) if c else None
            if a is not None and k in RATE_KEYS:
                a/=100
                if not 0<=a<=1:raise ValueError(f'Invalid rate {k}: {a}')
            v[k]=a
        data[pid]=v
    return data,{'columns':cols,'mapping':mapping,'rows':len(data),'nonmissing':{k:sum(v[k] is not None for v in data.values()) for k in BASE}}

def source(year,kind,args):
    path=args.source_dir/f'savant_contact_{kind}_{year}.csv'
    supplied=getattr(args,f'{kind}_{year}')
    if supplied:raw=supplied.read_bytes();origin=str(supplied)
    elif args.offline:raw=path.read_bytes();origin=str(path)
    else:
        with urlopen(Request(url(year,kind),headers={'User-Agent':'Mozilla/5.0','Accept':'text/csv,*/*'}),timeout=60) as r:raw=r.read(20_000_001)
        if len(raw)>20_000_000:raise ValueError('Oversize response')
        origin='download'
    data,meta=parse(raw,year)
    if len(data)<400:raise ValueError(f'Unexpectedly small source: {len(data)} rows')
    if not supplied and not args.offline:path.write_bytes(raw)
    return data,{**meta,'url':url(year,kind),'origin':origin,'sha256':hashlib.sha256(raw).hexdigest()}

def div(n,d):return n/d if d else None

def mean(v):return statistics.mean(v) if v else None

def valid(v,low,high):
    try:a=float(v)
    except (TypeError,ValueError):return None
    return a if not isinstance(v,bool) and math.isfinite(a) and low<=a<=high else None

def local(raw,year):
    rows=correct_rows(raw,year);s=compute(rows,season=year,_legacy_contact=True)
    # Independent event replay (not using production calculation helpers).
    bbe=[r for r in rows if str(r.get('description') or '').lower() in ('hit_into_play','hit_into_play_no_out','hit_into_play_score') or bool(r.get('is_bbe'))]
    ev=[];la=[];ev_pair=[];la_pair=[];quality=Counter();types=Counter();diag=Counter();examples=[];paired_barrels=0
    for r in bbe:
        e=valid(r.get('launch_speed'),0,130);a=valid(r.get('launch_angle'),-90,90);q=r.get('launch_speed_angle');t=str(r.get('bb_type') or '').lower()
        if e==0:diag['zero_ev']+=1;e=None
        if e is not None:ev.append(e)
        if a is not None:la.append(a)
        if e is not None and a is not None:
            ev_pair.append(e);la_pair.append(a);paired_barrels+=q==6
        if q in (1,2,3,4,5,6):quality[q]+=1
        if t in TYPES:types[t]+=1
        diag['bbe']+=1;diag['missing_ev']+=e is None;diag['missing_la']+=a is None;diag['missing_quality']+=q not in (1,2,3,4,5,6);diag['missing_type']+=t not in TYPES
        diag['quality_without_ev_or_la']+=q in (1,2,3,4,5,6) and (e is None or a is None)
        diag['barrel_without_ev_or_la']+=q==6 and (e is None or a is None)
        diag['untyped_pitch_bbe']+=str(r.get('pitch_type') or '').upper() in ('','UN','IN')
        diag['bbe_flag_description_disagree']+=bool(r.get('is_bbe'))!=(str(r.get('description') or '').lower() in ('hit_into_play','hit_into_play_no_out','hit_into_play_score'))
        if (e is None or a is None or q not in (1,2,3,4,5,6) or t not in TYPES) and len(examples)<5:examples.append({k:r.get(k) for k in FIELDS})
    n=len(bbe);qn=sum(quality.values());tn=sum(types.values());hard=sum(x>=95 for x in ev);sweet=sum(8<=x<=32 for x in la)
    ev90=statistics.quantiles(ev,n=10,method='inclusive')[8] if len(ev)>1 else ev[0] if ev else None
    base={'bbe':n,'avg_ev':mean(ev),'avg_la':mean(la),'ev90':ev90,'hard_hit':hard,'barrels':quality[6],'hard_hit_pct':div(hard,len(ev)),'barrel_pct':div(quality[6],qn),'sweet_spot_pct':div(sweet,len(la)),**{t:types[t] for t in TYPES},**{t+'_pct':div(types[t],tn) for t in TYPES}}
    installed={k:v['value'] for sec in ('contact_quality','batted_ball') for k,v in s[sec].items()};installed.update(bbe=s['counts']['bbe'],hard_hit=s['contact_quality']['hard_hit_pct']['numerator'],barrels=s['contact_quality']['barrel_pct']['numerator'],**{t:s['batted_ball'][t+'_pct']['numerator'] for t in TYPES})
    failures=[]
    for k,a in installed.items():
        b=base[k];tol=.000500001 if k in ('avg_ev','avg_la','ev90') else .000000501
        if (a is None)!=(b is None) or (a is not None and abs(a-b)>tol):failures.append({'metric':k,'installed':a,'replay':b})
    den=s['denominators'];expected={'bbe':n,'bbe_ev':len(ev),'bbe_la':len(la),'bbe_classified_quality':qn,'bbe_type_classified':tn}
    for k,b in expected.items():
        if den[k]!=b:failures.append({'denominator':k,'installed':den[k],'replay':b})
    variants={'replay':base,'all_bbe_denominator':{**base,'hard_hit_pct':div(hard,n),'barrel_pct':div(quality[6],n),'sweet_spot_pct':div(sweet,n),**{t+'_pct':div(types[t],n) for t in TYPES}},'paired_measurements':{**base,'avg_ev':mean(ev_pair),'avg_la':mean(la_pair),'hard_hit_pct':div(sum(x>=95 for x in ev_pair),len(ev_pair)),'sweet_spot_pct':div(sum(8<=x<=32 for x in la_pair),len(la_pair)),'barrel_pct':div(paired_barrels,len(ev_pair))},'measured_ev_bbe':{**base,'bbe':len(ev),'barrel_pct':div(sum(r.get('launch_speed_angle')==6 and (valid(r.get('launch_speed'),0,130) or 0)>0 for r in bbe),len(ev))},'classified_quality_bbe':{**base,'bbe':qn}}
    # Candidate ratios are diagnostic only; if numerator not a subset, do not present an invalid probability.
    for v in variants.values():
        for k in RATE_KEYS:
            if v[k] is not None and not 0<=v[k]<=1:v[k]=None
    return {'installed':installed,'variants':variants,'denominators':expected,'diagnostics':dict(diag),'quality_counts':dict(quality),'examples':examples,'failures':failures}

def summary(records,kind,variant,k):
    pairs=[]
    for r in records:
        a=(r['installed'] if variant=='installed' else r['variants'][variant]).get(k);b=(r['published'].get(kind) or {}).get(k)
        if a is not None and b is not None:pairs.append((a-b,r,a,b))
    ds=[p[0] for p in pairs];tol=.000500001 if k in RATE_KEYS else .050000001 if k in ('avg_ev','avg_la','ev90') else 0
    return {'n':len(ds),'mae':mean(list(map(abs,ds))),'bias':mean(ds),'max':max(map(abs,ds)) if ds else None,'within':sum(abs(d)<=tol for d in ds),'tolerance':tol,'largest':[{'id':r['id'],'name':r['name'],'local':a,'source':b,'difference':d,'bbe':r['installed']['bbe']} for d,r,a,b in sorted(pairs,key=lambda p:abs(p[0]),reverse=True)[:10]]}

def run(args):
    if args.output.resolve()==args.database.resolve():raise ValueError('Cannot overwrite database')
    args.source_dir.mkdir(parents=True,exist_ok=True)
    report={'status':'CONTACT_QUALITY_AUDIT_COMPLETE','scope':'Historical pre-reconciliation formula replay; read-only local SQLite; season-level comparisons; candidates diagnostic only; EV90 independent inclusive quantile replay, external only if available; rates fractions. No DB or model changes.','sources':{},'seasons':{},'internal_failures':[]}
    required={'statcast':('avg_ev','avg_la','hard_hit_pct','barrel_pct','sweet_spot_pct','bbe','barrels','hard_hit'),'custom':tuple(t+'_pct' for t in TYPES)}
    with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        if conn.execute("SELECT COUNT(*) FROM games WHERE game_type IS NULL OR game_type!='R'").fetchone()[0]:raise ValueError('Nonregular games present')
        for year in YEARS:
            print(f'Auditing {year} contact quality',flush=True);pub={};report['sources'][year]={}
            for kind in required:
                try:pub[kind],meta=source(year,kind,args)
                except Exception as e:pub[kind]={};meta={'url':url(year,kind),'error':str(e)};report['status']='CONTACT_QUALITY_AUDIT_SOURCE_INCOMPLETE'
                report['sources'][year][kind]=meta
            registry=conn.execute('SELECT h.mlb_id,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season=? ORDER BY h.mlb_id',(year,)).fetchall()
            coverage=(conn.execute('SELECT COUNT(*) FROM games WHERE season=?',(year,)).fetchone()[0],len(registry),conn.execute('SELECT COUNT(*) FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=?',(year,)).fetchone()[0])
            if coverage!=EXPECTED[year]:raise ValueError(f'Unexpected coverage {year}: {coverage}')
            records=[];total=Counter();ids={r[0] for r in registry}
            for pid,name in registry:
                rows=[dict(r) for r in conn.execute('SELECT '+','.join('p.'+f for f in FIELDS)+' FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=? ORDER BY p.game_pk,p.at_bat_number,p.pitch_number',(pid,year))]
                result=local(rows,year);total.update(result['diagnostics']);records.append({'id':pid,'name':name,'published':{k:v.get(pid) for k,v in pub.items()},**result})
                if result['failures']:report['internal_failures'].append({'season':year,'id':pid,'failures':result['failures']})
            groups={g:{kind:{v:{k:summary(rr,kind,v,k) for k in BASE} for v in ('installed','replay','all_bbe_denominator','paired_measurements','measured_ev_bbe','classified_quality_bbe')} for kind in required} for g,rr in [('all',records),('100_plus_bbe',[r for r in records if r['installed']['bbe']>=100])]}
            for kind,keys in required.items():
                if any(groups['all'][kind]['installed'][k]['n']==0 for k in keys):report['status']='CONTACT_QUALITY_AUDIT_SOURCE_INCOMPLETE'
            report['seasons'][year]={'profiles':len(records),'coverage':coverage,'matched':{k:len(ids&v.keys()) for k,v in pub.items()},'missing_ids':{k:sorted(ids-v.keys()) for k,v in pub.items()},'extra_ids':{k:sorted(v.keys()-ids) for k,v in pub.items()},'diagnostics':dict(total),'groups':groups,'records':records}
    if report['internal_failures']:report['status']='CONTACT_QUALITY_AUDIT_INTERNAL_DISCREPANCIES'
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    compact={y:{'profiles':s['profiles'],'matched':s['matched'],'diagnostics':s['diagnostics'],'installed':{g:{kind:{k:{a:v[a] for a in ('n','mae','bias','max','within')} for k,v in vv['installed'].items()} for kind,vv in gg.items()} for g,gg in s['groups'].items()},'candidate_mae_100_plus':{kind:{v:{k:m['mae'] for k,m in vv.items()} for v,vv in variants.items()} for kind,variants in s['groups']['100_plus_bbe'].items()}} for y,s in report['seasons'].items()}
    print(json.dumps({'status':report['status'],'sources':report['sources'],'internal_failure_count':len(report['internal_failures']),'first_failures':report['internal_failures'][:10],'seasons':compact,'report':str(args.output)},indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--output',type=Path,default=Path('contact_quality_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/contact_quality_audit'));p.add_argument('--offline',action='store_true')
    for y in YEARS:
        for k in ('statcast','custom'):p.add_argument(f'--{k}-{y}',type=Path)
    run(p.parse_args())
if __name__=='__main__':main()
