"""Read-only Pass 3: retrieve Savant event-level BBE, bunt and LA sweet-spot membership.
No production data or formulas changed. Cache is resumable; incomplete sources never pass.
"""
from __future__ import annotations
import argparse,csv,hashlib,io,json,math,sqlite3,statistics,time
from collections import Counter,defaultdict
from datetime import date,timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request,urlopen

FIELDS=('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')
SOURCE_KEYS=('game_pk','at_bat_number','pitch_number','batter','pitcher')
TYPES=('ground_ball','line_drive','fly_ball','popup')
BBE_DESCRIPTIONS=('hit_into_play','hit_into_play_no_out','hit_into_play_score')
FLAGS={'bbe':('is..hit..into..play',),'bunt':('is..hit..into..play','is..bunt'),'sweet':('is..hit..into..play','is..launch..angle..sweetspot')}
EXPECTED={2025:(2430,673,712528,124899),2026:(2429,662,716792,124620)}

def key(r,fields=FIELDS):return tuple(int(r[f]) for f in fields)
def val(x):
    if x is None or str(x).strip() in ('','NaN','nan','null','None'):return None
    a=float(x)
    if not math.isfinite(a):raise ValueError('Nonfinite source number')
    return a

def query(year,kind,start,end):
    flags='|'.join(f.replace('.',r'\.') for f in FLAGS[kind])+'|'
    params=dict(hfGT='R|',hfSea=f'{year}|',hfFlag=flags,game_date_gt=str(start),game_date_lt=str(end),player_type='batter',group_by='name',min_pitches=0,min_results=0,min_pas=0,all='true',type='details',minors='false',wbc='false')
    return 'https://baseballsavant.mlb.com/statcast_search/csv?'+urlencode(params,safe='|')

def parse(raw,year,start,end):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))); cols=set(reader.fieldnames or [])
    required=set(SOURCE_KEYS)|{'game_date','game_type','description','events','bb_type','launch_speed','launch_angle','launch_speed_angle'}
    if not required<=cols:raise ValueError('Missing source fields: '+str(sorted(required-cols)))
    rows={}
    for r in reader:
        k=key(r,SOURCE_KEYS); day=date.fromisoformat(r['game_date'])
        if day.year!=year or not start<=day<=end or r['game_type']!='R':raise ValueError(f'Wrong source scope: {k}')
        if k in rows:raise ValueError(f'Duplicate source key: {k}')
        # A source flag can disagree with the pitch description. Retain the
        # returned membership for diagnostic replay, never as certified truth.
        rows[k]={'events':r['events'] or None,'bb_type':r['bb_type'] or None,'launch_speed':val(r['launch_speed']),'launch_angle':val(r['launch_angle']),'launch_speed_angle':val(r['launch_speed_angle']),'pitch_type':r.get('pitch_type') or None,'des':r.get('des') or '', 'description':r['description'], 'type':r.get('type') or None, 'game_date':r['game_date']}
    if len(rows)>=29000:raise ValueError('Possible source truncation; rerun with smaller --days')
    return rows

def fetch(year,kind,start,end,args):
    path=args.source_dir/f'{year}_{kind}_{start}_{end}.csv';url=query(year,kind,start,end)
    if path.exists():raw=path.read_bytes();rows=parse(raw,year,start,end)
    elif args.offline:raise FileNotFoundError(path)
    else:
        for i in range(3):
            try:
                with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/csv,*/*'}),timeout=90) as res:raw=res.read(40_000_001)
                if len(raw)>40_000_000:raise ValueError('Oversize response; reduce --days')
                rows=parse(raw,year,start,end);break
            except Exception:
                if i==2:raise
                time.sleep(2*(i+1))
        path.write_bytes(raw);time.sleep(.3)
    return rows,{'kind':kind,'from':str(start),'to':str(end),'rows':len(rows),'description_exceptions':sum(r['description'] not in BBE_DESCRIPTIONS for r in rows.values()),'sha256':hashlib.sha256(raw).hexdigest(),'url':url,'file':str(path)}

def ratio(n,d):return n/d if d else None

def calculate(rows,bunts,sweets):
    n=len(rows);nonbunt=[r for k,r in rows.items() if k not in bunts]; ev=[r['launch_speed'] for r in nonbunt if r['launch_speed'] is not None and 0<r['launch_speed']<=130];la=[r['launch_angle'] for r in nonbunt if r['launch_angle'] is not None and -90<=r['launch_angle']<=90];ev_all=[r['launch_speed'] for r in rows.values() if r['launch_speed'] is not None and 0<r['launch_speed']<=130];la_all=[r['launch_angle'] for r in rows.values() if r['launch_angle'] is not None and -90<=r['launch_angle']<=90];q=sum(r['launch_speed_angle'] in (1,2,3,4,5,6) for r in rows.values());bar=sum(r['launch_speed_angle']==6 for r in rows.values());hard=sum(e>=95 for e in ev_all);sweet=sum(k in sweets for k in rows);types=Counter(r['bb_type'] for r in rows.values() if r['bb_type'] in TYPES)
    return {'bbe':n,'bunts':n-len(nonbunt),'avg_ev':statistics.mean(ev) if ev else None,'avg_la':statistics.mean(la) if la else None,'ev90':statistics.quantiles(ev,n=10,method='inclusive')[8] if len(ev)>1 else ev[0] if ev else None,'hard_hit':hard,'barrels':bar,'sweet_count':sweet,'hard_hit_pct':ratio(hard,n),'hard_measured_pct':ratio(hard,len(ev_all)),'barrel_pct':ratio(bar,n),'barrel_classified_pct':ratio(bar,q),'sweet_spot_pct':ratio(sweet,n),'sweet_measured_pct':ratio(sweet,len(la_all)),**{t:types[t] for t in TYPES},**{t+'_pct':ratio(types[t],sum(types.values())) for t in TYPES}}

def comparison(records,kind,metrics):
    out={}
    for m,pub in metrics.items():
        pairs=[(r['fresh'][m]-r['published'][kind][pub],r['id']) for r in records if r['fresh'][m] is not None and (r['published'].get(kind) or {}).get(pub) is not None]
        a=[d for d,_ in pairs];tol=.05+1e-9 if pub in ('avg_ev','avg_la') else .0005+1e-9 if pub.endswith('_pct') else 0
        out[m]={'n':len(a),'mae':statistics.mean(map(abs,a)) if a else None,'bias':statistics.mean(a) if a else None,'max':max(map(abs,a)) if a else None,'within':sum(abs(d)<=tol for d in a),'largest':[{'id':i,'delta':d} for d,i in sorted(pairs,key=lambda x:abs(x[0]),reverse=True)[:10]]}
    return out

def run(args):
    if not 1<=args.days<=14:raise ValueError('--days must be 1–14')
    if args.output.resolve() in (args.database.resolve(),args.previous.resolve()):raise ValueError('Output must be separate')
    prev=json.loads(args.previous.read_text(encoding='utf-8'))
    if prev['status']!='CONTACT_ELIGIBILITY_DIAGNOSTIC_COMPLETE':raise ValueError('Need completed eligibility report')
    args.source_dir.mkdir(parents=True,exist_ok=True)
    report={'status':'CONTACT_SOURCE_FLAGS_COMPLETE','scope':'Read-only; fresh Savant event keys, candidate replay, no production changes. Source filters must reconcile to reference rates before adoption.','seasons':{},'errors':[]}
    review_required=False
    for year in (2025,2026):
        with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as db:
            db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON')
            dates=db.execute('SELECT min(game_date),max(game_date),count(*) FROM games WHERE season=? AND game_type=\'R\'',(year,)).fetchone();start,end=map(date.fromisoformat,dates[:2]); ids={r[0] for r in db.execute('SELECT mlb_id FROM hitter_seasons WHERE season=?',(year,))};n=db.execute('SELECT count(*) FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.season=?',(year,)).fetchone()[0]
            raw=[dict(r) for r in db.execute('SELECT '+','.join('p.'+f for f in FIELDS+('events','bb_type','launch_speed','launch_angle','launch_speed_angle','pitch_type'))+' FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.season=? AND (p.is_bbe=1 OR p.description IN (\'hit_into_play\',\'hit_into_play_no_out\',\'hit_into_play_score\'))',(year,))]
        if (dates[2],len(ids),n,len(raw))!=EXPECTED[year] or ids!={r['id'] for r in prev['seasons'][str(year)]['records']}:raise ValueError(f'Unexpected local population {year}')
        local={key(r):r for r in raw};del raw
        fresh={k:{} for k in FLAGS};sources=[];fail=[]
        for kind in FLAGS:
            day=start
            # Bunt-only query is small; others stay below CSV detail limits.
            step=(end-start).days+1 if kind=='bunt' else args.days
            while day<=end:
                last=min(end,day+timedelta(days=step-1));print(f'{year} {kind}: {day} to {last}',flush=True)
                try:
                    rows,meta=fetch(year,kind,day,last,args)
                    if fresh[kind].keys() & rows.keys():raise ValueError('Overlapping source keys')
                    fresh[kind].update(rows);sources.append(meta)
                except Exception as e:
                    fail.append({'kind':kind,'from':str(day),'to':str(last),'error':str(e)});break
                day=last+timedelta(days=1)
            if fail:break
        if fail:
            report['errors']+=fail;report['seasons'][str(year)]={'sources':sources,'errors':fail};report['status']='CONTACT_SOURCE_FLAGS_INCOMPLETE';break
        exceptions={k:[{'key':list(key_), 'source':r} for key_,r in rows.items() if r['description'] not in BBE_DESCRIPTIONS] for k,rows in fresh.items()}
        # Reopen local rows for exceptions, even if the local BBE predicate excluded them.
        exception_keys={tuple(e['key']) for es in exceptions.values() for e in es}
        local_exception_rows={}
        with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as db:
            db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON')
            for k in sorted(exception_keys):
                matches=db.execute('SELECT '+','.join(FIELDS+('description','events','is_bbe','bb_type','launch_speed','launch_angle','launch_speed_angle','pitch_type'))+' FROM pitches WHERE '+' AND '.join(f+'=?' for f in FIELDS),k).fetchall()
                local_exception_rows[k]=[dict(r) for r in matches]
        for es in exceptions.values():
            for e in es:e['local_matches']=local_exception_rows[tuple(e['key'])]
        if exception_keys:review_required=True
        bbe=fresh['bbe'];bunts=set(fresh['bunt']);sweets=set(fresh['sweet']);only_bunt=bunts-bbe.keys();only_sweet=sweets-bbe.keys()
        # Validate source subset and nontrivial flag response; the published count/rate comparisons below are separate evidence.
        if only_bunt or only_sweet or not 0<len(bunts)<len(bbe)*.05 or not .15*len(bbe)<len(sweets)<.5*len(bbe):
            report['status']='CONTACT_SOURCE_FLAGS_INCOMPLETE';report['errors'].append({'season':year,'error':'Flag subsets or league-wide counts unexpected','bbe':len(bbe),'bunt':len(bunts),'sweet':len(sweets),'bunt_outside_bbe':len(only_bunt),'sweet_outside_bbe':len(only_sweet)});report['seasons'][str(year)]={'sources':sources,'description_exceptions':exceptions,'source_counts':{k:len(v) for k,v in fresh.items()},'flag_subset_examples':{'bunt_outside_bbe':[list(k) for k in sorted(only_bunt)[:20]],'sweet_outside_bbe':[list(k) for k in sorted(only_sweet)[:20]]}};continue
        by=defaultdict(dict)
        for k,r in bbe.items():by[k[3]][k]=r
        rec=[]
        for r in prev['seasons'][str(year)]['records']:
            rec.append({'id':r['id'],'name':r['name'],'published':r['published'],'fresh':calculate(by[r['id']],bunts,sweets),'original_bbe':r['installed']['bbe']})
        changes=[];counts=Counter();boundary=Counter();examples=[]
        for k in sorted(local.keys()|bbe.keys()):
            a=local.get(k);b=bbe.get(k)
            if a is None or b is None:
                counts['source_only' if a is None else 'local_only']+=1
                if b is None:counts['local_only_event:'+str(a['events'])]+=1
                changes.append({'key':k,'local':a,'source':b});continue
            diff={f:[a[f],b[f]] for f in ('bb_type','launch_speed','launch_angle','launch_speed_angle') if a[f]!=b[f]}
            if diff:
                counts.update(diff.keys());changes.append({'key':k,'changes':diff})
            angle=b['launch_angle'];actual=k in sweets
            if angle is not None:
                boundary[f'{angle:g}|{int(actual)}']+=1
                if actual!=(8<=angle<=32) and angle not in (8,32) and len(examples)<20:examples.append({'key':k,'angle':angle,'sweet':actual})
            else:boundary[f'missing|{int(actual)}']+=1
        metrics={m:m for m in ('bbe','avg_ev','avg_la','hard_hit','barrels','hard_hit_pct','barrel_pct','sweet_spot_pct')};metrics.update(hard_measured_pct='hard_hit_pct',barrel_classified_pct='barrel_pct',sweet_measured_pct='sweet_spot_pct')
        cm={**metrics,**{m:m for t in TYPES for m in (t,t+'_pct')}}
        groups={g:{'statcast':comparison(rr,'statcast',metrics),'custom':comparison(rr,'custom',cm)} for g,rr in [('all',rec),('100_plus_bbe',[r for r in rec if r['original_bbe']>=100])]}
        report['seasons'][str(year)]={'sources':sources,'description_exceptions':exceptions,'description_exception_counts':{k:len(v) for k,v in exceptions.items()},'source_counts':{k:len(v) for k,v in fresh.items()},'local_bbe':len(local),'source_extra_player_ids':sorted(set(by)-ids),'change_counts':dict(counts),'changes':changes,'boundary_counts':dict(boundary),'nonboundary_examples':examples,'groups':groups,'records':rec,'bunt_keys':[list(k) for k in sorted(bunts)],'sweet_keys':[list(k) for k in sorted(sweets)]}
    if review_required and report['status']=='CONTACT_SOURCE_FLAGS_COMPLETE':report['status']='CONTACT_SOURCE_FLAGS_REVIEW_REQUIRED'
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    print(json.dumps({'status':report['status'],'errors':report['errors'],'seasons':{y:{'source_counts':s.get('source_counts'),'description_exception_counts':{k:len(v) for k,v in s.get('description_exceptions',{}).items()},'description_exception_examples':{k:v[:3] for k,v in s.get('description_exceptions',{}).items()},'change_counts':s.get('change_counts'),'boundary_8_32':{k:v for k,v in s.get('boundary_counts',{}).items() if k.split('|')[0] in ('8','32','missing')},'mae_100_plus':{kind:{m:{'n':v['n'],'mae':v['mae'],'within':v['within']} for m,v in mm.items()} for kind,mm in s.get('groups',{}).get('100_plus_bbe',{}).items()}} for y,s in report['seasons'].items()},'report':str(args.output)},indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--previous',type=Path,default=Path('contact_eligibility_audit.json'));p.add_argument('--output',type=Path,default=Path('contact_source_flags_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/contact_source_flags'));p.add_argument('--days',type=int,default=14);p.add_argument('--offline',action='store_true');run(p.parse_args())
if __name__=='__main__':main()
