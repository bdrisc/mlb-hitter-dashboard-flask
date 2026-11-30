"""Pass 4: read-only replay of advanced bat mechanics; Savant comparison by season and batting side.

Candidate populations and sign transforms are diagnostic only. No database writes,
no production overrides, no refit or re-evaluation of frozen Swing+ models.
"""
from __future__ import annotations
import argparse, csv, hashlib, io, json, math, re, sqlite3, statistics
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

YEARS=(2025,2026)
EXPECTED={2025:(2430,673,712528),2026:(2429,662,716792)}
COLS={'attack_angle':'attack_angle','tilt':'swing_path_tilt','attack_direction':'attack_direction',
      'contact_x':'intercept_ball_minus_batter_pos_x_inches','contact_y':'intercept_ball_minus_batter_pos_y_inches'}
ALIASES={'attack_angle':('attack_angle','avg_attack_angle','attack_angle_avg'),
         'tilt':('avg_plane_vertical_angle','swing_path_tilt','avg_swing_path_tilt','swing_path_tilt_avg'),
         'attack_direction':('attack_direction_pullopp','avg_attack_direction_pullopp','attack_direction','avg_attack_direction'),
         'contact_x':('avg_intercept_x_vs_batter','intercept_ball_minus_batter_pos_x_inches','avg_intercept_ball_minus_batter_pos_x_inches'),
         'contact_y':('avg_intercept_y_vs_batter','intercept_ball_minus_batter_pos_y_inches','avg_intercept_ball_minus_batter_pos_y_inches')}
SWING={'swinging_strike','swinging_strike_blocked','foul','foul_tip','hit_into_play','hit_into_play_no_out','hit_into_play_score','missed_bunt','foul_bunt','bunt_foul_tip','swinging_pitchout'}
CONTACT={'foul','foul_bunt','bunt_foul_tip','hit_into_play','hit_into_play_no_out','hit_into_play_score'}
IN_PLAY={'hit_into_play','hit_into_play_no_out','hit_into_play_score'}
BUNT={'missed_bunt','foul_bunt','bunt_foul_tip'}
KEYS=('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')
POPULATIONS=('installed','bounded_swings','nonbunt_swings','competitive','contact','contact_plus_foul_tip','in_play','all_measured_pitches')
TRANSFORMS=('raw','flip_L','flip_R','abs')


def number(v):
    if v is None or isinstance(v,bool): return None
    if str(v).strip() in ('','-','--','---','.---','N/A','null','NaN','nan'):return None
    try:x=float(v)
    except (ValueError,TypeError,OverflowError):return None
    return x if math.isfinite(x) else None


def source_url(year,scope):
    return 'https://baseballsavant.mlb.com/leaderboard/bat-tracking/swing-path-attack-angle?'+urlencode(dict(type='batter',seasonStart=year,seasonEnd=year,gameType='Regular',minSwings=1,minGroupSwings=1,batSide='' if scope=='all' else scope,team='',csv='true'))


def parse_source(raw,year,scope):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    columns=reader.fieldnames or []
    idcol=next((k for k in ('player_id','savant_batter_id','batter_id','mlbam_id','id') if k in columns),None)
    if not idcol:raise ValueError(f'No recognized player ID: {columns}')
    mapping={k:next((c for c in choices if c in columns),None) for k,choices in ALIASES.items()}
    ncol=next((c for c in ('n_swings','swings','swings_competitive') if c in columns),None)
    sidecol=next((c for c in ('bat_side_formatted','bat_side','batter_side','stand','side') if c in columns),None)
    rows={}; side_counts=Counter(); side_mismatches=[]
    for r in reader:
        val=str(r.get(idcol) or '').strip()
        if not val:raise ValueError('Missing source player ID')
        if not re.fullmatch(r'\d+',val):raise ValueError(f'Unrecognized player ID format: {val}')
        pid=int(val)
        for k in ('year','season','season_start','season_end'):
            if r.get(k) not in (None,'',str(year)):raise ValueError(f'Source season mismatch: {k}={r.get(k)}')
        if pid in rows:raise ValueError(f'Duplicate player ID {pid}; source may have grouped rows')
        side=str(r.get(sidecol) or '').strip().upper() if sidecol else ''
        side_counts[side or 'not_supplied']+=1
        if scope in ('L','R') and side and side!=scope:side_mismatches.append((pid,side))
        rows[pid]={k:number(r.get(c)) if c else None for k,c in mapping.items()}
        rows[pid]['source_swings']=number(r.get(ncol)) if ncol else None
    meta={'columns':columns,'id_column':idcol,'side_column':sidecol,'side_counts':dict(side_counts),'side_mismatches':side_mismatches[:20],
          'mapping':mapping,'count_column':ncol,'rows':len(rows),'nonmissing':{k:sum(r[k] is not None for r in rows.values()) for k in (*COLS,'source_swings')}}
    if not rows:raise ValueError('Empty source')
    if not any(meta['nonmissing'][k] for k in ('attack_angle','tilt','attack_direction')):raise ValueError(f'No usable angle fields: {columns}')
    # A side filter's response may identify switch hitters with S (roster side),
    # rather than the selected batting side. Do not certify side parity if ambiguous.
    meta['side_scope_confirmed_by_csv']=scope=='all' or (bool(sidecol) and not side_mismatches and set(side_counts)=={scope})
    return rows,meta


def read_source(year,scope,args):
    path=args.source_dir/f'savant_swing_path_{year}_{scope}.csv';url=source_url(year,scope)
    if args.offline:raw=path.read_bytes()
    else:
        with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/csv,*/*'}),timeout=90) as r:raw=r.read(20_000_001)
        if len(raw)>20_000_000:raise ValueError('Oversize response')
    # Retain returned bytes for schema investigation even on validation failure.
    if not args.offline:path.write_bytes(raw)
    rows,meta=parse_source(raw,year,scope)
    if len(rows)<(300 if scope=='all' else 80):raise ValueError(f'Unexpectedly small source: {len(rows)}')
    return rows,{**meta,'url':url,'file':str(path),'sha256':hashlib.sha256(raw).hexdigest(),'origin':'cache' if args.offline else 'download'}


def valid(field,value,bounded=True):
    v=number(value)
    if v is None:return None
    if field=='tilt' and not bounded:return v  # installed alias bug
    lo,hi=(-200,200) if field.startswith('contact_') else (-181,181)
    return v if lo<v<hi else None


def independent_competitive(rows):
    speeds=[]
    for r in rows:
        d=str(r.get('description') or '').lower();v=number(r.get('bat_speed'))
        speeds.append(v if d in SWING and d not in BUNT and v is not None and 0<v<130 else None)
    ranked=sorted((v for v in speeds if v is not None),reverse=True)
    threshold=ranked[math.ceil(.9*len(ranked))-1] if ranked else None
    result=[]
    for r,v in zip(rows,speeds):
        ev=number(r.get('launch_speed'));d=str(r.get('description') or '').lower()
        result.append(v is not None and (v>=threshold or (v>=60 and (bool(r.get('is_bbe')) or d in IN_PLAY) and ev is not None and 90<=ev<131)))
    return result


def transform(v,side,mode):
    if mode=='raw':return v
    if mode=='abs':return abs(v)
    if side not in ('L','R'):return None
    return -v if side==mode[-1] else v


def summarize(rows,competitive,bunt_keys):
    sums=defaultdict(list);diagnostics=Counter();ranges={}; descriptions=defaultdict(Counter)
    for r,comp in zip(rows,competitive):
        d=str(r.get('description') or '').lower();sw=d in SWING;side=r.get('batter_side')
        bunt=d in BUNT or r.get('events') in ('sac_bunt','sac_bunt_double_play') or tuple(r.get(k) for k in KEYS) in bunt_keys
        flags={'installed':sw,'bounded_swings':sw,'nonbunt_swings':sw and not bunt,'competitive':sw and comp,'contact':d in CONTACT,'contact_plus_foul_tip':d in CONTACT or d=='foul_tip','in_play':d in IN_PLAY,'all_measured_pitches':True}
        diagnostics['pitches']+=1;diagnostics['swings']+=sw;diagnostics['competitive']+=comp
        diagnostics['identified_bunt_swings']+=sw and bunt
        for f,c in COLS.items():
            v=number(r.get(c))
            if v is None:
                diagnostics[f'{f}/missing_on_swing']+=sw
                if r.get(c) is not None:diagnostics[f'{f}/invalid_numeric']+=1
                continue
            rg=ranges.setdefault(f,[v,v]);rg[0]=min(rg[0],v);rg[1]=max(rg[1],v)
            descriptions[f][d]+=1
            diagnostics[f'{f}/on_non_swing']+=not sw
            diagnostics[f'{f}/zero']+=v==0
            diagnostics[f'{f}/outside_bounds_on_swing']+=sw and valid(f,v) is None
            for pop,eligible in flags.items():
                if not eligible:continue
                x=valid(f,v,bounded=pop!='installed')
                if x is None:continue
                for mode in TRANSFORMS if f in ('attack_direction','contact_x') else ('raw',):
                    z=transform(x,side,mode)
                    if z is not None:sums[(pop,mode,f)].append(z)
    candidates={}
    for pop in POPULATIONS:
        for mode in TRANSFORMS:
            if mode!='raw' and pop=='installed':continue
            label=pop if mode=='raw' else f'{pop}/{mode}'
            candidates[label]={}
            for f in COLS:
                vals=sums.get((pop,mode if f in ('attack_direction','contact_x') else 'raw',f),[])
                candidates[label][f]={'n':len(vals),'value':statistics.fmean(vals) if vals else None}
    return {'candidates':candidates,'diagnostics':dict(diagnostics),'ranges':ranges,'descriptions':{k:dict(v) for k,v in descriptions.items()}}


def compare(profiles,refs,scope):
    out={}; matched=set(profiles)&set(refs)
    labels=next(iter(profiles.values()))['candidates'] if profiles else {}
    for cohort in ('all','100_plus_measured'):
        out[cohort]={}
        for candidate in labels:
            metrics={}
            for f in COLS:
                pairs=[];base_n=0
                for pid in matched:
                    p=profiles[pid]['candidates'];base=p['installed'][f];src=refs[pid][f]
                    if src is None or base['value'] is None or (cohort!='all' and base['n']<100):continue
                    base_n+=1;v=p[candidate][f]
                    if v['value'] is None:continue
                    pairs.append((pid,v['value']-src,v['value'],src,v['n']))
                metrics[f]={'n':len(pairs),'baseline_pairs':base_n,'mae':statistics.fmean(abs(x[1]) for x in pairs) if pairs else None,
                            'bias':statistics.fmean(x[1] for x in pairs) if pairs else None,'max':max((abs(x[1]) for x in pairs),default=None),
                            'within_0_05':sum(abs(x[1])<=.050001 for x in pairs),'largest':[{'id':x[0],'error':x[1],'local':x[2],'source':x[3],'n':x[4]} for x in sorted(pairs,key=lambda x:abs(x[1]),reverse=True)[:8]]}
            out[cohort][candidate]=metrics
    return out


def season_audit(conn,year,refs,bunt_keys,summary_fn,expected=None,*,runtime_population="installed"):
    if runtime_population not in ("installed", "competitive"):
        raise ValueError("Unsupported runtime population")
    reg={r[0]:r[1] for r in conn.execute('SELECT h.mlb_id,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season=?',(year,))}
    counts=tuple(conn.execute('SELECT (SELECT count(*) FROM games WHERE season=?),(SELECT count(*) FROM hitter_seasons WHERE season=?),(SELECT count(*) FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.season=?)',(year,year,year)).fetchone())
    if expected and counts!=expected:raise ValueError(f'Unexpected database coverage {year}: {counts}')
    cols=tuple(dict.fromkeys((*KEYS,'description','events','is_bbe','bat_speed','launch_speed','swing_length','batter_side','pitcher_throws',*COLS.values())))
    q='SELECT '+','.join('p.'+k for k in cols)+' FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.season=? ORDER BY p.batter_id,p.game_pk,p.at_bat_number,p.pitch_number'
    cursor=conn.execute(q,(year,)); profiles={s:{} for s in ('all','L','R')};failures=[];checks=0;seen=set()
    diag=defaultdict(Counter); desc=defaultdict(Counter);ranges={}
    for pid,group in groupby(cursor,key=lambda x:x['batter_id']):
        rows=[dict(x) for x in group];seen.add(pid);competitive=independent_competitive(rows)
        for scope in ('all','L','R','vs_L','vs_R'):
            pairs=[(r,c) for r,c in zip(rows,competitive) if scope=='all' or (scope in ('L','R') and r['batter_side']==scope) or (scope.startswith('vs_') and r['pitcher_throws']==scope[-1])]
            if not pairs and scope!='all':continue
            subset=[r for r,c in pairs]; flags=[c for r,c in pairs]
            p=summarize(subset,flags,bunt_keys)
            # Historical candidate names remain unchanged for reference replay.
            # The revised runtime has a distinct measured and included denominator.
            actual=summary_fn([{**r,'_competitive_swing_v1':c} for r,c in pairs])['metrics']
            for f in COLS:
                ref=p['candidates'][runtime_population][f];got=actual[f];checks+=1
                measured_ref=p['candidates']['bounded_swings' if runtime_population=='competitive' else 'installed'][f]['n']
                included_ok=runtime_population!='competitive' or got.get('included')==ref['n']
                if got['measured']!=measured_ref or not included_ok or (got['value'] is None)!=(ref['value'] is None) or (ref['value'] is not None and abs(got['value']-ref['value'])>0.00005001):
                    failures.append({'player':pid,'scope':scope,'metric':f,'installed':got,'replay':ref,'runtime_population':runtime_population})
            if scope in profiles:profiles[scope][pid]={'name':reg.get(pid),'candidates':p['candidates'],'diagnostics':p['diagnostics']}
            if scope=='all':
                diag['all'].update(p['diagnostics'])
                for f,values in p['descriptions'].items():desc[f].update(values)
                for f,(a,b) in p['ranges'].items():
                    v=ranges.setdefault(f,[a,b]);v[0]=min(v[0],a);v[1]=max(v[1],b)
            elif scope in ('L','R'):diag[scope].update(p['diagnostics'])
    if seen!=set(reg):failures.append({'registry_only':sorted(set(reg)-seen),'pitch_only':sorted(seen-set(reg))})
    result={'coverage':counts,'profiles':len(reg),'internal_checks':checks,'internal_failures':failures,'diagnostics':{k:dict(v) for k,v in diag.items()},'raw_ranges':ranges,'measured_description_counts':{k:dict(v) for k,v in desc.items()},'comparisons':{},'player_profiles':profiles}
    for scope,ref in refs.items():
        local=profiles[scope]
        result['comparisons'][scope]={'matched':len(set(local)&set(ref)),'local_only':sorted(set(local)-set(ref)),'source_only':sorted(set(ref)-set(local)),'metrics':compare(local,ref,scope)}
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'))
    parser.add_argument('--source-dir',type=Path,default=Path('data/cache/advanced_swing_audit'))
    parser.add_argument('--offline',action='store_true');parser.add_argument('--output',type=Path,default=Path('advanced_swing_mechanics_audit.json'))
    args=parser.parse_args()
    from app.services import swing_mechanics
    # The original JSON is an immutable pre-correction baseline for the final API audit.
    if hasattr(swing_mechanics, 'ADVANCED_FIELDS'):
        parser.error('Pre-correction audit retired after reconciliation. Preserve the original JSON; use tools.audit_phase8_local --advanced-report advanced_swing_mechanics_audit.json instead.')
    args.source_dir.mkdir(parents=True,exist_ok=True)
    _summary=swing_mechanics._summary
    from app.services.contact_quality_reconciliation import index
    report={'status':'ADVANCED_SWING_AUDIT_COMPLETE','scope':'Read-only SQLite; raw bat mechanics only. Official BBE bunt flags exclude known in-play bunts in a diagnostic candidate, not all attempted bunts. Source side scope must be confirmed. No frozen model changes.','sources':{},'seasons':{},'errors':[]}
    try:
        with sqlite3.connect(args.database.resolve().as_uri()+'?mode=ro',uri=True) as conn:
            conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
            for year in YEARS:
                print(f'Auditing {year} advanced swing mechanics',flush=True)
                refs={};report['sources'][str(year)]={}
                for scope in ('all','L','R'):
                    try:refs[scope],meta=read_source(year,scope,args);report['sources'][str(year)][scope]=meta
                    except Exception as e:report['errors'].append({'season':year,'scope':scope,'error':str(e)})
                report['seasons'][str(year)]=season_audit(conn,year,refs,index(year)[2],_summary,EXPECTED[year])
    except Exception as e:report['errors'].append({'error':str(e)})
    failures=sum(len(s['internal_failures']) for s in report['seasons'].values())
    ambiguous=any(not m['side_scope_confirmed_by_csv'] for scopes in report['sources'].values() for m in scopes.values())
    missing=any(m['nonmissing'][k]==0 for scopes in report['sources'].values() for m in scopes.values() for k in COLS)
    unmatched=any(c['source_only'] for s in report['seasons'].values() for c in s['comparisons'].values())
    if report['errors'] or len(report['seasons'])!=2:report['status']='ADVANCED_SWING_AUDIT_INCOMPLETE'
    elif failures or ambiguous or missing or unmatched:report['status']='ADVANCED_SWING_AUDIT_REVIEW_REQUIRED'
    report['internal_failure_count']=failures
    report['limitations']=['CSV fields not present are not externally verified.','Source comparison uses matched profiles with a baseline measured value; candidate sample sizes are reported separately.','Side responses are diagnostic when source side metadata is ambiguous.','Sign transforms are sensitivity tests, not approved production conventions.','The local competitive-swing rule is only an approximation and is not changed.']
    args.output.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8')
    compact={}
    for year,s in report['seasons'].items():
        compact[year]={k:s[k] for k in ('profiles','internal_checks','diagnostics','raw_ranges')}
        compact[year]['candidate_mae_100_plus']={scope:{candidate:{f:{'n':x['n'],'mae':None if x['mae'] is None else round(x['mae'],6)} for f,x in mets.items()} for candidate,mets in c['metrics']['100_plus_measured'].items() if candidate in POPULATIONS or candidate in ('bounded_swings/flip_L','bounded_swings/flip_R','bounded_swings/abs','competitive/flip_L','competitive/flip_R')} for scope,c in s['comparisons'].items()}
        compact[year]['first_failures']=s['internal_failures'][:10]
    print(json.dumps({'status':report['status'],'sources':report['sources'],'internal_failure_count':failures,'errors':report['errors'],'seasons':compact,'report':str(args.output)},indent=2,allow_nan=False))

if __name__=='__main__':main()
