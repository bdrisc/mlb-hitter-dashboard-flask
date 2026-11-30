"""Read-only follow-up: compare saved candidate aggregates to hash-verified CSVs."""
from __future__ import annotations
import argparse,csv,hashlib,io,json,math,statistics
from pathlib import Path

FIELDS={'attack_angle':'attack_angle','tilt':'swing_tilt','attack_direction':'attack_direction','contact_y':'avg_intercept_y_vs_batter'}
YEARS=('2025','2026'); SCOPES=('all','L','R')
EXPECTED={'2025':{'all':671,'L':304,'R':435},'2026':{'all':660,'L':308,'R':429}}
CANDIDATES=('installed','bounded_swings','nonbunt_swings','competitive','contact','contact_plus_foul_tip','in_play','all_measured_pitches')

def numeric(v):
    if v is None or str(v).strip() in ('','--','-','NA','N/A','null'): return None
    x=float(v)
    if not math.isfinite(x):raise ValueError('Nonfinite source value')
    return x

def load_csv(path,meta,scope,expected):
    raw=path.read_bytes(); digest=hashlib.sha256(raw).hexdigest()
    if digest!=meta['sha256']:raise ValueError(f'Changed source bytes: {path}')
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    required={'id','side','competitive_swings',*FIELDS.values()}
    if not required.issubset(reader.fieldnames or []):raise ValueError(f'Missing columns: {required-set(reader.fieldnames or [])}')
    result={}
    for r in reader:
        pid=str(int(r['id']));side=r['side'].strip().upper()
        if pid in result or side not in ('L','R') or (scope!='all' and side!=scope):raise ValueError(f'Duplicate ID or wrong side: {pid}/{side}')
        count=numeric(r['competitive_swings'])
        if count is None or count<1 or count!=int(count):raise ValueError(f'Invalid count: {pid}/{count}')
        result[pid]={**{k:numeric(r[c]) for k,c in FIELDS.items()},'count':int(count),'side':side}
    if len(result)!=expected or len(result)!=meta['rows']:raise ValueError(f'Unexpected row count: {path}')
    return result

def stats(pairs):
    # tuples (id, local, source), always same eligible baseline per metric
    errors=[(p,a-b,a,b) for p,a,b in pairs]
    return {'n':len(errors),'mae':statistics.fmean(abs(x[1]) for x in errors) if errors else None,
            'bias':statistics.fmean(x[1] for x in errors) if errors else None,
            'max':max((abs(x[1]) for x in errors),default=None),'exact':sum(abs(x[1])<1e-9 for x in errors),
            'within_0_05':sum(abs(x[1])<=.050001 for x in errors),
            'largest':[{'id':p,'difference':e,'local':a,'source':b} for p,e,a,b in sorted(errors,key=lambda x:abs(x[1]),reverse=True)[:10]]}

def compare(profiles,refs):
    missing=sorted(set(refs)-set(profiles))
    if missing:raise ValueError(f'Source IDs missing local candidates: {missing[:10]}')
    result={}
    for cohort in ('all','100_plus_measured'):
        result[cohort]={}
        for cand in CANDIDATES:
            result[cohort][cand]={}
            for f in FIELDS:
                pairs=[];baseline=0
                for pid,src in refs.items():
                    p=profiles[pid]['candidates']; old=p['installed'][f];v=p[cand][f]['value']
                    if old['value'] is None or src[f] is None or (cohort!='all' and old['n']<100):continue
                    baseline+=1
                    if v is not None:pairs.append((pid,v,src[f]))
                result[cohort][cand][f]={**stats(pairs),'baseline_pairs':baseline}
    counts={}
    for cohort in ('all','100_plus_measured'):
        p=[(pid,profiles[pid]['diagnostics'].get('competitive',0),r['count']) for pid,r in refs.items() if cohort=='all' or profiles[pid]['candidates']['installed']['attack_angle']['n']>=100]
        counts[cohort]={**stats(p),'source_total':sum(x[2] for x in p),'local_total':sum(x[1] for x in p)}
    return {'matched':len(refs),'local_only':sorted(set(profiles)-set(refs)),'metrics':result,'competitive_count':counts}

def scope_check(refs):
    # Compare published all vs side counts and weighted means for IDs appearing on both sides.
    ids=set(refs['L'])&set(refs['R'])&set(refs['all']);pairs=[];dominant=[];weighted={f:[] for f in FIELDS}
    for pid in sorted(ids):
        a,l,r=(refs[s][pid] for s in SCOPES);n=l['count']+r['count']
        pairs.append((pid,n,a['count']));dominant.append((pid,refs[a['side']][pid]['count'],a['count']))
        for f in FIELDS:
            if all(x[f] is not None for x in (a,l,r)):
                weighted[f].append((pid,(l[f]*l['count']+r[f]*r['count'])/n,a[f]))
    return {'two_side_source_ids':len(ids),'all_vs_sum_side_counts':stats(pairs),'all_vs_reported_side_count':stats(dominant),'all_vs_count_weighted_side_means':{f:stats(p) for f,p in weighted.items()},'note':'Weighted means are diagnostic: published metric-specific measurement counts may differ from competitive swing counts.'}

def run(report_path,source_dir):
    raw=report_path.read_bytes();old=json.loads(raw)
    if old.get('status') not in ('ADVANCED_SWING_AUDIT_REVIEW_REQUIRED','ADVANCED_SWING_AUDIT_COMPLETE') or old.get('errors') or old.get('internal_failure_count')!=0:raise ValueError('Original audit not clean enough to reuse')
    out={'status':'ADVANCED_SWING_REFERENCE_REPLAY_COMPLETE','original_report_sha256':hashlib.sha256(raw).hexdigest(),'seasons':{},'limitations':['Reuses saved player aggregates, not a fresh database replay.','Contact Position X has no equivalent in these CSVs.','Side-weighted means are diagnostic only. No production changes.']}
    for y in YEARS:
        refs={};season=old['seasons'][y];s={}
        for scope in SCOPES:
            meta=old['sources'][y][scope];path=source_dir/f'savant_swing_path_{y}_{scope}.csv'
            refs[scope]=load_csv(path,meta,scope,EXPECTED[y][scope]);s[scope]=compare(season['player_profiles'][scope],refs[scope]);s[scope]['source_sha256']=meta['sha256']
        s['scope_diagnostics']=scope_check(refs);out['seasons'][y]=s
    return out

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--audit',type=Path,default=Path('advanced_swing_mechanics_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/advanced_swing_audit'));p.add_argument('--output',type=Path,default=Path('advanced_swing_reference_replay.json'));a=p.parse_args()
    out=run(a.audit,a.source_dir);a.output.write_text(json.dumps(out,indent=2,allow_nan=False),encoding='utf-8')
    compact={}
    for y,s in out['seasons'].items():
        compact[y]={}
        for scope in SCOPES:
            v=s[scope];compact[y][scope]={'matched':v['matched'],'100_plus_measured':{c:{f:{k:d[k] for k in ('n','baseline_pairs','mae','max')} for f,d in v['metrics']['100_plus_measured'][c].items()} for c in ('installed','competitive')},'competitive_count':{k:v['competitive_count']['all'][k] for k in ('n','mae','bias','max','exact','source_total','local_total')}}
        d=s['scope_diagnostics'];compact[y]['scope_diagnostics']={'two_side_source_ids':d['two_side_source_ids'],**{k:{m:d[k][m] for m in ('n','mae','exact','max')} for k in ('all_vs_sum_side_counts','all_vs_reported_side_count')}}
    print(json.dumps({'status':out['status'],'seasons':compact,'report':str(a.output),'limitations':out['limitations']},indent=2))

if __name__=='__main__':main()
