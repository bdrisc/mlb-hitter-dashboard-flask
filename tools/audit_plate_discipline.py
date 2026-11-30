"""Pass 2: read-only discipline comparison and zone convention diagnostics.
Run from project root. No application or database writes; reference CSVs are cached.
"""
from __future__ import annotations
import argparse, csv, hashlib, io, json, math, sqlite3, statistics
from collections import Counter
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from app.services.hitter_stats import compute, TRACKED_DESCRIPTIONS, SWINGING_DESCRIPTIONS, WHIFF_DESCRIPTIONS, CONTACT_DESCRIPTIONS
from app.services.phase4_visuals import _pitch_stats, create_visuals
from app.services.phase3_analysis import validate_filters
from app.services.phase7_discipline import eligible as context_eligible, location as context_location

YEARS=(2025,2026)
EXPECTED={2025:(2430,673,712528),2026:(2429,662,716792)}
FIELDS=('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id','description','events','pitch_type','zone','plate_x','plate_z','sz_top','sz_bot','balls','strikes','is_swing','is_whiff','is_contact','pitcher_throws','batter_side')
RATE_FIELDS={
 'swing_pct':('swing_percent',), 'whiff_pct':('whiff_percent',),
 'zone_pct':('in_zone_percent','zone_percent'),
 'z_swing_pct':('z_swing_percent','zone_swing_percent','iz_swing_percent'),
 'chase_pct':('oz_swing_percent','chase_percent','out_zone_swing_percent'),
 'z_contact_pct':('iz_contact_percent','z_contact_percent','zone_contact_percent','in_zone_contact_percent'),
 'o_contact_pct':('oz_contact_percent','chase_contact_percent','out_zone_contact_percent'),
 'contact_pct':('contact_percent',), 'swstr_pct':('swstr_percent','swinging_strike_percent'),
}
# iz_contact_percent is the Savant selection key; export headers may differ.
SELECTIONS='pa,pitches,swing_percent,whiff_percent,in_zone_percent,z_swing_percent,oz_swing_percent,iz_contact_percent,oz_contact_percent'
BUNTS={'missed_bunt','foul_bunt','bunt_foul_tip'}
PHYSICAL=set(TRACKED_DESCRIPTIONS)
HALF=17/24
# 2.9-inch diameter is an illustrative ball size, not an ABS certification.
RADIUS=2.9/24

def url(year):
    return 'https://baseballsavant.mlb.com/leaderboard/custom?'+urlencode(dict(year=year,type='batter',filter='',min=1,selections=SELECTIONS,chart='false',x='pa',y='pa',r='no',chartType='beeswarm',sort='pa',sortDir='desc',csv='true'))

def number(v):
    if v is None or str(v).strip() in ('','-','--','---','.---','N/A','null','NaN'):return None
    a=float(str(v).strip().rstrip('%'))
    if not math.isfinite(a):raise ValueError('Nonfinite source value')
    return a

def parse_csv(raw,year,unit='percent'):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    cols=reader.fieldnames or []
    id_col=next((c for c in ('player_id','id','mlbam_id') if c in cols),None)
    if id_col is None:raise ValueError(f'No MLBAM ID column: {cols}')
    mapping={k:next((c for c in aliases if c in cols),None) for k,aliases in RATE_FIELDS.items()}
    if not mapping['swing_pct'] or not mapping['whiff_pct']:raise ValueError(f'Missing required swing/whiff columns: {cols}')
    countcol=next((c for c in ('pitches','total_pitches','pitch_count','pitches_seen') if c in cols),None)
    data={}
    for r in reader:
        if not r.get(id_col):continue
        if r.get('year') not in (None,'',str(year)) or r.get('season') not in (None,'',str(year)):
            raise ValueError('Unexpected source year')
        pid=int(r[id_col]);v={}
        if pid in data:raise ValueError(f'Duplicate player ID {pid}')
        for k,c in mapping.items():
            value=number(r.get(c)) if c else None
            if value is not None:
                if unit=='fraction' and '%' in str(r[c]):raise ValueError('Percent sign in fraction input')
                value=value/(100 if unit=='percent' else 1)
                if not 0<=value<=1:raise ValueError(f'Invalid rate {k}={value}; check --rate-unit')
            v[k]=value
        v['pitches']=number(r.get(countcol)) if countcol else None
        v['pa']=number(r.get('pa'))
        # Derived only, not independently published. The product uses rounded source rates.
        v['derived_contact_pct']=None if v['whiff_pct'] is None else 1-v['whiff_pct']
        v['derived_swstr_pct']=None if v['swing_pct'] is None or v['whiff_pct'] is None else v['swing_pct']*v['whiff_pct']
        data[pid]=v
    return data,{'columns':cols,'column_mapping':mapping,'pitch_count_column':countcol,'pitch_count_nonmissing':sum(v['pitches'] is not None for v in data.values()),'rate_unit':unit,'rows':len(data)}

def source(year,args):
    path=args.source_dir/f'savant_discipline_{year}.csv'
    supplied=getattr(args,f'csv_{year}')
    if supplied:raw=supplied.read_bytes();origin=str(supplied)
    elif args.offline:raw=path.read_bytes();origin=str(path)
    else:
        with urlopen(Request(url(year),headers={'User-Agent':'Mozilla/5.0','Accept':'text/csv,*/*'}),timeout=60) as response:raw=response.read(20_000_001)
        if len(raw)>20_000_000:raise ValueError('Unexpected source response size')
        origin='download'
    parsed,meta=parse_csv(raw,year,args.rate_unit)
    if len(parsed)<400:raise ValueError(f'Source unexpectedly small: {len(parsed)} rows')
    if not args.offline and not supplied:path.write_bytes(raw)
    return parsed,{**meta,'source_url':url(year),'input':origin,'sha256':hashlib.sha256(raw).hexdigest(),'cache_file':str(path) if not supplied else None}

def div(n,d):return n/d if d else None

def geom(r,ball=False):
    vals=[r.get(c) for c in ('plate_x','plate_z','sz_bot','sz_top')]
    if any(v is None or not math.isfinite(v) for v in vals):return None
    x,z,bot,top=vals
    # Match the current chart's guardrails. Geometry is not an official ABS ruling.
    if not (-10<=x<=10 and -5<=z<=10 and .25<=bot<=3.5 and 1.5<=top<=6 and .5<=top-bot<=4):return None
    dx=max(abs(x)-HALF,0);dz=max(bot-z,z-top,0)
    return dx*dx+dz*dz <= (RADIUS**2 if ball else 0)

def coded(r):
    z=r.get('zone')
    return True if z in range(1,10) else False if z in range(11,15) else None

def accumulate(c,z,s,w,t):
    c['pitches']+=1;c['swings']+=s;c['whiffs']+=w;c['contacts']+=t
    if z is not None:
        key='in' if z else 'out';c[key]+=1;c[key+'_swings']+=s;c[key+'_contacts']+=t

def values(c):
    return {'swing_pct':div(c['swings'],c['pitches']), 'whiff_pct':div(c['whiffs'],c['swings']), 'swstr_pct':div(c['whiffs'],c['pitches']), 'contact_pct':div(c['contacts'],c['swings']), 'zone_pct':div(c['in'],c['in']+c['out']), 'z_swing_pct':div(c['in_swings'],c['in']), 'chase_pct':div(c['out_swings'],c['out']), 'z_contact_pct':div(c['in_contacts'],c['in_swings']), 'o_contact_pct':div(c['out_contacts'],c['out_swings']), 'pitches':c['pitches']}

VARIANTS=('replay','foul_tip_contact','no_bunts','foul_tip_contact_no_bunts','include_untyped_physical','geometry_center','geometry_ball_overlap')

def local(rows,year,chart=False):
    stats=compute(rows,season=year)
    installed={k:v['value'] for k,v in stats['discipline'].items()}
    installed['pitches']=stats['counts']['tracked_eligible_pitches']
    counters={k:Counter() for k in VARIANTS};diag=Counter();vocab=Counter();bydesc=Counter();zonepairs=Counter();context=Counter();flag_examples=[];untyped=Counter()
    for r in rows:
        d=str(r.get('description') or '').lower();p=str(r.get('pitch_type') or '').upper()
        vocab[f'{d}|{p}']+=1
        s=d in SWINGING_DESCRIPTIONS;w=d in WHIFF_DESCRIPTIONS;t=d in CONTACT_DESCRIPTIONS
        g=geom(r);b=geom(r,True);z=coded(r)
        eligible=d in PHYSICAL and p not in ('','UN','IN')
        if context_eligible(r):
            context['eligible']+=1;loc=context_location(r)
            if loc is not None:
                context['located']+=1;context['inside']+=loc[0];context['swings']+=bool(r['is_swing']);context['in_swings']+=bool(r['is_swing']) and loc[0];context['out_swings']+=bool(r['is_swing']) and not loc[0]
        if d in PHYSICAL:
            if p in ('','UN','IN'):untyped[f"{p or 'blank'}|{d}"]+=1
            accumulate(counters['include_untyped_physical'],z,s,w,t)
        if not eligible:
            diag['excluded_rows']+=1;bydesc['excluded:'+d]+=1;continue
        diag['eligible']+=1;bydesc['included:'+d]+=1
        diag['stored_swing_flag_diff']+=bool(r['is_swing'])!=s;diag['stored_whiff_flag_diff']+=bool(r['is_whiff'])!=w;diag['stored_contact_flag_diff']+=bool(r['is_contact'])!=t
        if any((bool(r['is_swing'])!=s,bool(r['is_whiff'])!=w,bool(r['is_contact'])!=t)):
            flag_examples.append({**{k:r.get(k) for k in ('game_pk','at_bat_number','pitch_number','batter_id','description','pitch_type','is_swing','is_whiff','is_contact')},'expected_flags':[s,w,t]})
        for k,v in [('coded_zone',z),('center_zone',g),('ball_overlap_zone',b)]:
            if v is None:diag[k+'_missing']+=1
            else:diag[k+'_located']+=1;diag[k+'_inside']+=v
        if z is not None and g is not None:
            zonepairs[f'coded_{int(z)}_center_{int(g)}']+=1
            diag['coded_center_disagree']+=z!=g
        if g is not None and b is not None:diag['center_ball_disagree']+=g!=b
        accumulate(counters['replay'],z,s,w,t)
        for variant,zz,ww,tt in [('foul_tip_contact',z,w and d!='foul_tip',t or d=='foul_tip'),('geometry_center',g,w,t),('geometry_ball_overlap',b,w,t)]:accumulate(counters[variant],zz,s,ww,tt)
        if d not in BUNTS:
            accumulate(counters['no_bunts'],z,s,w,t);accumulate(counters['foul_tip_contact_no_bunts'],z,s,w and d!='foul_tip',t or d=='foul_tip')
    vs={k:values(c) for k,c in counters.items()}
    checks=[]
    for k,v in installed.items():
        a=vs['replay'][k]
        if (a is None)!=(v is None) or (a is not None and abs(a-v)>0.00000050001):checks.append('installed_replay:'+k)
    c=counters['replay'];ps=_pitch_stats(rows)
    if any(ps[k]!=c[v] for k,v in [('tracked','pitches'),('swings','swings'),('whiffs','whiffs'),('out_zone','out'),('chases','out_swings')]):checks.append('chart_pitch_stats')
    if c['swings']!=c['whiffs']+c['contacts']:checks.append('swing_partition')
    if chart:
        visual=create_visuals(rows,year,validate_filters(season=year)); cells=visual['location']['zone_grid']['cells'];counts=visual['by_count']
        if (sum(x['pitches'] for x in cells)!=diag['coded_zone_located'] or sum(x['pitches'] for x in cells if 1<=x['zone']<=9)!=diag['coded_zone_inside'] or sum(x['swings'] for x in cells if 1<=x['zone']<=9)!=c['in_swings'] or sum(x['swings'] for x in cells if 11<=x['zone']<=14)!=c['out_swings']):checks.append('chart_zone_grid')
        if sum(x['tracked'] for x in counts)!=c['pitches'] or sum(x['swings'] for x in counts)!=c['swings'] or sum(x['whiffs'] for x in counts)!=c['whiffs']:checks.append('chart_count_grid')
    return {'installed':installed,'variants':vs,'denominators':{k:dict(v) for k,v in counters.items()},'diagnostics':dict(diag),'zone_pairs':dict(zonepairs),'context_population':dict(context),'description_counts':dict(bydesc),'description_pitch_types':dict(vocab),'local_terminal_pa':stats['counts']['pa'],'chart_checked':chart,'internal_failures':checks,'stored_flag_examples':flag_examples,'untyped_physical_descriptions':dict(untyped)}

def summarize(records,variant,metric,source_key):
    pairs=[]
    for r in records:
        a=(r['installed'] if variant=='installed' else r['variants'][variant]).get(metric);b=(r.get('published') or {}).get(source_key)
        if a is not None and b is not None:pairs.append((a-b,r,a,b))
    d=[p[0] for p in pairs];tol=5 if metric=='pitches' else .005
    return {'n':len(d),'mae':round(statistics.mean(map(abs,d)),8) if d else None,'bias':round(statistics.mean(d),8) if d else None,'max':round(max(map(abs,d)),8) if d else None,'within':sum(abs(e)<=tol+1e-10 for e in d),'tolerance':tol,'largest':[{'id':r['mlbam_id'],'name':r['name'],'local':a,'published':b,'difference':round(e,8),'tracked':r['installed']['pitches']} for e,r,a,b in sorted(pairs,key=lambda p:abs(p[0]),reverse=True)[:10]]}

def run(args):
    if args.output.resolve()==args.database.resolve():raise ValueError('Cannot overwrite DB')
    args.source_dir.mkdir(parents=True,exist_ok=True)
    report={'status':'PLATE_DISCIPLINE_AUDIT_COMPLETE','scope':'Read-only SQLite; season-level published comparison; geometry candidates are diagnostics not official ABS or Savant classifications. Rates are fractions; derived contact and SwStr from rounded published rates are not independent source metrics. No model refits or application changes.','seasons':{},'sources':{},'internal_failures':[]}
    with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        if conn.execute("SELECT COUNT(*) FROM games WHERE game_type IS NULL OR game_type!='R'").fetchone()[0]:raise ValueError('Nonregular games present')
        for year in YEARS:
            print(f'Auditing {year} plate discipline',flush=True)
            try:pub,meta=source(year,args)
            except Exception as e:pub={};meta={'source_url':url(year),'error':str(e)};report['status']='PLATE_DISCIPLINE_AUDIT_SOURCE_INCOMPLETE'
            report['sources'][year]=meta
            registry=conn.execute('SELECT h.mlb_id,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season=? ORDER BY h.mlb_id',(year,)).fetchall()
            coverage=(conn.execute('SELECT COUNT(*) FROM games WHERE season=?',(year,)).fetchone()[0],len(registry),conn.execute('SELECT COUNT(*) FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=?',(year,)).fetchone()[0])
            if coverage!=EXPECTED[year]:raise ValueError(f'Unexpected coverage {year}: {coverage}')
            records=[];totals={k:Counter() for k in ('diagnostics','zone_pairs','context_population','description_counts','description_pitch_types')}
            ids={r[0] for r in registry};sample={r[0] for r in registry[::max(1,len(registry)//20)]}|{592450,660271}
            for pid,name in registry:
                rows=[dict(r) for r in conn.execute('SELECT '+','.join('p.'+f for f in FIELDS)+' FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=? ORDER BY p.game_pk,p.at_bat_number,p.pitch_number',(pid,year))]
                result=local(rows,year,pid in sample)
                for k in totals:totals[k].update(result.pop(k) if k in ('description_counts','description_pitch_types') else result[k])
                if result['internal_failures']:report['internal_failures'].append({'year':year,'id':pid,'failures':result['internal_failures']})
                records.append({'mlbam_id':pid,'name':name,'published':pub.get(pid),**result})
            metrics={k:k for k in RATE_FIELDS};metrics['pitches']='pitches'
            if not any((v.get('contact_pct') is not None) for v in pub.values()):metrics['contact_pct']='derived_contact_pct'
            if not any((v.get('swstr_pct') is not None) for v in pub.values()):metrics['swstr_pct']='derived_swstr_pct'
            groups={name:{variant:{k:summarize(rr,variant,k,src) for k,src in metrics.items()} for variant in ('installed',)+VARIANTS} for name,rr in [('all',records),('500_plus_local_tracked_pitches',[r for r in records if r['installed']['pitches']>=500])]}
            report['seasons'][year]={'profiles':len(records),'matched':len(ids&pub.keys()),'missing_published_ids':sorted(ids-pub.keys()),'extra_published_ids':sorted(pub.keys()-ids),'chart_profiles_checked':sum(r['chart_checked'] for r in records),'totals':{k:dict(v) for k,v in totals.items()},'comparison_source_fields':metrics,'groups':groups,'records':records}
            # Missing comparison columns are explicit, never silently promoted to a pass.
            if pub and any(groups['all']['installed'][k]['n']==0 for k in ('swing_pct','whiff_pct','zone_pct','z_swing_pct','chase_pct','z_contact_pct','o_contact_pct')):report['status']='PLATE_DISCIPLINE_AUDIT_SOURCE_INCOMPLETE'
    if report['internal_failures']:report['status']='PLATE_DISCIPLINE_AUDIT_INTERNAL_DISCREPANCIES'
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    summary={'status':report['status'],'sources':report['sources'],'internal_failure_count':len(report['internal_failures']),'first_failures':report['internal_failures'][:10],'seasons':{y:{'profiles':s['profiles'],'matched':s['matched'],'chart_profiles_checked':s['chart_profiles_checked'],'diagnostics':s['totals']['diagnostics'],'zone_pairs':s['totals']['zone_pairs'],'stored_flag_examples':[e for r in s['records'] for e in r['stored_flag_examples']][:20],'untyped_physical_descriptions':dict(sum((Counter(r['untyped_physical_descriptions']) for r in s['records']),Counter())),'installed':{g:{k:{a:v[a] for a in ('n','mae','bias','max','within')} for k,v in gg['installed'].items()} for g,gg in s['groups'].items()},'candidate_mae_500_plus':{v:{k:x['mae'] for k,x in m.items()} for v,m in s['groups']['500_plus_local_tracked_pitches'].items()}} for y,s in report['seasons'].items()},'report':str(args.output)}
    print(json.dumps(summary,indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--output',type=Path,default=Path('plate_discipline_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/plate_discipline_audit'));p.add_argument('--offline',action='store_true');p.add_argument('--csv-2025',type=Path);p.add_argument('--csv-2026',type=Path);p.add_argument('--rate-unit',choices=['percent','fraction'],default='percent');run(p.parse_args())
if __name__=='__main__':main()
