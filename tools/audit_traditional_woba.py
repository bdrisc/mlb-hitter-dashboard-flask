"""Pass 1: read-only regular-season batting arithmetic vs MLB Stats API and stored FG.
Run from project root. Downloads only reference files; never updates application/DB.
"""
from __future__ import annotations
import argparse, csv, hashlib, io, json, math, sqlite3, statistics
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from app.services.hitter_stats import compute, FG_WOBA_WEIGHTS
from app.services.traditional_scoring import KEYS, correct_rows, official_credit_rows, load_ledger, verify_event

YEARS=(2025,2026)
EXPECTED={2025:(2430,673,712528),2026:(2429,662,716792)}
MLB_COUNTS={'pa':'plateAppearances','ab':'atBats','h':'hits','double':'doubles','triple':'triples','hr':'homeRuns','bb':'baseOnBalls','ibb':'intentionalWalks','hbp':'hitByPitch','sf':'sacFlies','sh':'sacBunts','ci':'catchersInterference','so':'strikeOuts','tb':'totalBases'}
MLB_RATES={'avg':'avg','obp':'obp','slg':'slg','ops':'ops','babip':'babip'}
FG_KEYS=('pa','avg','obp','slg','ops','iso','babip','k_pct','bb_pct','woba')
WEIGHT_KEYS={'ubb':'wBB','hbp':'wHBP','single':'w1B','double':'w2B','triple':'w3B','home_run':'wHR'}
GUTS='https://www.fangraphs.com/tools/guts?type=cn'
COUNT_KEYS=set(MLB_COUNTS)|{'single','xbh'}

def num(v):
    if v is None or str(v).strip() in ('','-','--','—','-.---','.---','---','N/A','null'):return None
    f=float(v)
    if not math.isfinite(f):raise ValueError(f'Nonfinite source value {v}')
    return f

def divide(a,b):return a/b if b else None

def get(url):
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'*/*'}),timeout=60) as r:
        raw=r.read(20_000_001)
    if len(raw)>20_000_000:raise ValueError('Unexpected source response size')
    return raw

def mlb_url(year,offset):
    return 'https://statsapi.mlb.com/api/v1/stats?'+urlencode(dict(stats='season',group='hitting',season=year,sportIds=1,gameType='R',playerPool='ALL',limit=1000,offset=offset,sortStat='plateAppearances',order='desc'))

def parse_mlb_page(raw,year):
    blocks=json.loads(raw)['stats']
    if len(blocks)!=1:raise ValueError('Expected exactly one hitting season block')
    block=blocks[0]
    if block.get('type',{}).get('displayName')!='season' or block.get('group',{}).get('displayName')!='hitting':raise ValueError('Unexpected MLB source type/group')
    out={}
    for s in block['splits']:
        if str(s.get('season'))!=str(year):raise ValueError('Unexpected MLB season')
        if s.get('sport',{}).get('id',1)!=1 or s.get('gameType','R')!='R':raise ValueError('Unexpected MLB scope')
        pid=int(s['player']['id']);st=s['stat']
        if pid in out:raise ValueError(f'Duplicate MLB player {pid}; do not sum team splits')
        vals={k:num(st.get(v)) for k,v in MLB_COUNTS.items()}
        # CI may be absent in some source schemas; retain null rather than assume zero.
        for k in COUNT_KEYS & vals.keys():
            if vals[k] is not None and (vals[k]<0 or vals[k]!=int(vals[k])):raise ValueError(f'Invalid count {k}: {pid}')
        if any(vals[k] is None for k in ('pa','ab','h','double','triple','hr','bb','ibb','hbp','sf','sh','so','tb')):raise ValueError(f'Missing required MLB count {pid}')
        vals['single']=vals['h']-vals['double']-vals['triple']-vals['hr'];vals['xbh']=vals['double']+vals['triple']+vals['hr']
        vals.update({k:num(st.get(v)) for k,v in MLB_RATES.items()})
        out[pid]=vals
    return out,block.get('totalSplits')

def mlb_source(year,source_dir,offline):
    records={};pages=[];offset=0
    while True:
        path=source_dir/f'mlb_hitting_{year}_offset_{offset}.json';url=mlb_url(year,offset)
        raw=path.read_bytes() if offline else get(url)
        page,total=parse_mlb_page(raw,year)
        if set(records)&set(page):raise ValueError('Duplicate IDs across MLB pages')
        records.update(page)
        if not offline:path.write_bytes(raw)
        pages.append({'url':url,'sha256':hashlib.sha256(raw).hexdigest(),'rows':len(page),'total_splits':total,'file':str(path)})
        if not page or (total is not None and len(records)>=int(total)):break
        if total is None and len(page)<1000:break
        offset+=len(page)
        if offset>3000:raise ValueError('Unexpected MLB pagination')
    if total is not None and len(records)!=int(total):raise ValueError('Incomplete MLB pagination')
    if len(records)<400:raise ValueError('MLB leaderboard unexpectedly small')
    return records,pages

def derived(c,weights):
    h,ab,pa,bb,ibb,hbp,sf,so,hr,tb=(c[k] for k in ('h','ab','pa','bb','ibb','hbp','sf','so','hr','tb'))
    avg=divide(h,ab);slg=divide(tb,ab);obp=divide(h+bb+hbp,ab+bb+hbp+sf)
    den=ab+bb-ibb+hbp+sf
    numer=weights['ubb']*(bb-ibb)+weights['hbp']*hbp+sum(weights[k]*c[k if k!='home_run' else 'hr'] for k in ('single','double','triple','home_run'))
    return {'avg':avg,'slg':slg,'obp':obp,'ops':obp+slg if obp is not None and slg is not None else None,'iso':slg-avg if avg is not None else None,'babip':divide(h-hr,ab-so-hr+sf),'k_pct':divide(so,pa),'bb_pct':divide(bb,pa),'woba':divide(numer,den)}

def local_values(rows,year):
    stats=compute(rows,season=year)
    vals={k:v for k,v in stats['counts'].items() if k in COUNT_KEYS}
    vals.update({('woba' if k=='woba_fg_weights' else k):v['value'] for k,v in stats['traditional'].items()})
    return vals,stats['event_counts'],stats['review_flags'].get('unknown_terminal_events',0)

def summarize(records,source,key,local_key='local'):
    pairs=[(r,(r.get(local_key) or {}).get(key), (r.get(source) or {}).get(key)) for r in records]
    pairs=[(r,a,b) for r,a,b in pairs if a is not None and b is not None]
    diffs=[(a-b,r,a,b) for r,a,b in pairs]
    d=[x[0] for x in diffs];tol=0 if key in COUNT_KEYS else .0005 if key not in ('k_pct','bb_pct') else .0005
    return {'paired_n':len(d),'local_available':sum((r.get(local_key) or {}).get(key) is not None for r in records),'source_available':sum((r.get(source) or {}).get(key) is not None for r in records),'mae':round(statistics.mean(map(abs,d)),9) if d else None,'bias':round(statistics.mean(d),9) if d else None,'max_abs_error':round(max(map(abs,d)),9) if d else None,'within_tolerance':sum(abs(e)<=tol+1e-10 for e in d),'tolerance':tol,'display_matches':sum(round(a,0 if key in COUNT_KEYS else 3)==round(b,0 if key in COUNT_KEYS else 3) for _,a,b in pairs),'over_010':sum(abs(e)>.010000001 for e in d) if key not in COUNT_KEYS else None,'largest':[{'mlbam_id':r['mlbam_id'],'name':r['name'],'pa':r['local']['pa'],'local':a,'source':b,'difference':round(e,9)} for e,r,a,b in sorted(diffs,key=lambda x:abs(x[0]),reverse=True)[:10] if abs(e)>tol+1e-10]}

def parse_weights(rows):
    result={}
    for r in rows:
        if str(r.get('Season','')).strip() not in ('2025','2026'):continue
        year=int(r['Season']);v={k:num(r[col]) for k,col in WEIGHT_KEYS.items()}
        if year in result or any(x is None or not 0<x<4 for x in v.values()):raise ValueError('Invalid or duplicate Guts season weights')
        result[year]=v
    if set(result)!=set(YEARS):raise ValueError('Both Guts seasons required')
    return result

def weights_source(args):
    try:
        if args.weights_csv:
            raw=args.weights_csv.read_bytes();rows=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))));origin=str(args.weights_csv)
        else:
            import pandas as pd
            path=args.source_dir/'fangraphs_guts.html'
            raw=path.read_bytes() if args.offline else get(GUTS)
            if not args.offline:path.write_bytes(raw)
            tables=pd.read_html(io.StringIO(raw.decode('utf-8',errors='replace')))
            table=next(t for t in tables if {'Season',*WEIGHT_KEYS.values()}<=set(t.columns))
            rows=table.to_dict('records');origin=GUTS
        weights=parse_weights(rows)
        return weights,{'status':'available','source':origin,'sha256':hashlib.sha256(raw).hexdigest(),'weights':weights,'installed':FG_WOBA_WEIGHTS,'match':{y:weights[y]==FG_WOBA_WEIGHTS[y] for y in YEARS}}
    except Exception as e:
        return {},{'status':'unverified','error':str(e),'installed':FG_WOBA_WEIGHTS,'note':'No weight change; optional --weights-csv with Season,wBB,wHBP,w1B,w2B,w3B,wHR from Guts.'}

def run(args):
    if args.output.resolve()==args.database.resolve():raise ValueError('Output cannot overwrite database')
    args.source_dir.mkdir(parents=True,exist_ok=True)
    weights,wmeta=weights_source(args)
    report={'status':'TRADITIONAL_WOBA_AUDIT_COMPLETE','scope':'Read-only local SQLite; official MLB regular-season hitting totals, existing ID-linked FG snapshots; season-level only; corrected official outcome ledger and raw counts recorded separately. No production changes. Tolerances descriptive, not release gates.','weights':wmeta,'seasons':{}}
    with sqlite3.connect(args.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        if conn.execute("SELECT COUNT(*) FROM games WHERE game_type IS NULL OR game_type!='R'").fetchone()[0]:raise ValueError('Nonregular games present; abort')
        ledger=load_ledger()
        verified=[]
        for e in ledger['row_corrections']+ledger['strikeout_transfers']:
            row=conn.execute("SELECT p.game_pk,p.at_bat_number,p.pitch_number,p.batter_id,p.pitcher_id,p.events FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=? AND "+" AND ".join("p."+k+"=?" for k in KEYS),(e['season'],*[e[k] for k in KEYS])).fetchone()
            verify_event(dict(row) if row else None,e)
            verified.append(e['game_pk'])
        cached_feeds_verified=0
        cached_feeds_missing=[]
        for e in ledger['row_corrections']+ledger['strikeout_transfers']:
            path=Path('data/cache/traditional_game_reconciliation')/f"game_feed_{e['game_pk']}.json"
            if not path.is_file():
                cached_feeds_missing.append(e['game_pk']);continue
            if hashlib.sha256(path.read_bytes()).hexdigest()!=e['feed_sha256']:
                raise ValueError(f"Scoring feed hash mismatch: {e['game_pk']}")
            cached_feeds_verified+=1
        report['scoring_ledger_verification']={'rows_verified':len(verified),'games_verified':len(set(verified)),
            'cached_feed_hashes_verified':cached_feeds_verified,'cached_feeds_missing':cached_feeds_missing}
        for year in YEARS:
            print(f'Auditing {year} MLB regular-season totals',flush=True)
            mlb,pages=mlb_source(year,args.source_dir,args.offline)
            registry=conn.execute('SELECT h.mlb_id,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season=? ORDER BY h.mlb_id',(year,)).fetchall()
            games=conn.execute('SELECT COUNT(*) FROM games WHERE season=?',(year,)).fetchone()[0]
            pitches=conn.execute('SELECT COUNT(*) FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=?',(year,)).fetchone()[0]
            if (games,len(registry),pitches)!=EXPECTED[year]:raise ValueError(f'Unexpected local coverage {year}: {(games,len(registry),pitches)}')
            fg={r['mlb_id']:dict(r) for r in conn.execute('SELECT mlb_id,values_json,source_url,source_as_of,file_sha256 FROM fangraphs_season_snapshots WHERE season=?',(year,))}
            records=[];ids=set();unknown={}
            for pid,name in registry:
                ids.add(pid)
                # Traditional arithmetic depends only on terminal events. Run installed compute, not an independently rewritten PA event map.
                rows=[dict(r) for r in conn.execute("SELECT p.game_pk,p.at_bat_number,p.pitch_number,p.batter_id,p.pitcher_id,p.events,p.description,p.pitch_type FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=? AND p.events IS NOT NULL AND p.events!='' ORDER BY p.game_pk,p.at_bat_number,p.pitch_number",(pid,year))]
                raw_local,_,_=local_values(rows,year)
                def fetch_raw(e):
                    row=conn.execute("SELECT p.game_pk,p.at_bat_number,p.pitch_number,p.batter_id,p.pitcher_id,p.events FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.season=? AND "+" AND ".join("p."+k+"=?" for k in KEYS),(year,*[e[k] for k in KEYS])).fetchone()
                    return dict(row) if row else None
                corrected=official_credit_rows(correct_rows(rows,year),year,pid,fetch_raw)
                local,event_counts,n_unknown=local_values(corrected,year)
                if n_unknown:unknown[pid]=n_unknown
                m=mlb.get(pid);f=fg.get(pid);pubfg=json.loads(f['values_json']) if f else None
                d=derived(m,FG_WOBA_WEIGHTS[year]) if m else None
                record={'mlbam_id':pid,'name':name,'local':local,'raw_local':raw_local,'mlb':m,'mlb_derived':d,'fangraphs':pubfg,'event_counts':event_counts,'unknown_terminal_events':n_unknown}
                if year in weights:
                    record['local_current_weights']=derived(local,weights[year])
                    if m:record['mlb_current_weights']=derived(m,weights[year])
                records.append(record)
            keys={'mlb':sorted(COUNT_KEYS|set(MLB_RATES)), 'mlb_derived':list(derived({'h':0,'ab':0,'pa':0,'bb':0,'ibb':0,'hbp':0,'sf':0,'so':0,'hr':0,'tb':0,'single':0,'double':0,'triple':0},FG_WOBA_WEIGHTS[year])), 'fangraphs':FG_KEYS}
            # Separate candidate weight comparison from production arithmetic.
            groups={group:{src:{k:summarize(rr,src,k) for k in ks} for src,ks in keys.items()} for group,rr in [('all',records),('pa_100_plus',[r for r in records if r['local']['pa']>=100])]}
            for group,rr in [('all',records),('pa_100_plus',[r for r in records if r['local']['pa']>=100])]:
                groups[group]['mlb_installed_weights_vs_fangraphs']={'woba':summarize(rr,'fangraphs','woba','mlb_derived')}
                if year in weights:
                    groups[group]['local_current_weights_vs_fangraphs']={'woba':summarize(rr,'fangraphs','woba','local_current_weights')}
                    groups[group]['mlb_current_weights_vs_fangraphs']={'woba':summarize(rr,'fangraphs','woba','mlb_current_weights')}
            report['seasons'][str(year)]={'profiles':len(registry),'mlb_matched':sum(r['mlb'] is not None for r in records),'fg_matched':sum(r['fangraphs'] is not None for r in records),'missing_mlb':[r['mlbam_id'] for r in records if r['mlb'] is None],'missing_fg':[r['mlbam_id'] for r in records if r['fangraphs'] is None],'extra_mlb_ids':sorted(set(mlb)-ids),'extra_mlb_positive_pa_ids':sorted(pid for pid in set(mlb)-ids if mlb[pid]['pa']>0),'extra_fg_ids':sorted(set(fg)-ids),'unknown_terminal_events':unknown,'mlb_sources':pages,'fg_provenance':sorted({(r['source_url'],r['source_as_of'],r['file_sha256']) for r in fg.values()}),'groups':groups,'records':records}
    discrepancies=[{'season':y,'mlbam_id':r['mlbam_id'],'name':r['name'],'metric':k,'local':r['local'].get(k),'official':r['mlb'].get(k)} for y,ss in report['seasons'].items() for r in ss['records'] if r['mlb'] is not None for k in sorted(COUNT_KEYS) if r['mlb'].get(k) is not None and r['local'].get(k)!=r['mlb'].get(k)]
    report['count_discrepancies']=discrepancies
    report['scoring_reconciliation_status']='PASS' if not discrepancies and all(not ss['missing_mlb'] and not ss['extra_mlb_positive_pa_ids'] and not ss['unknown_terminal_events'] for ss in report['seasons'].values()) else 'FAIL'
    args.output.parent.mkdir(parents=True,exist_ok=True);tmp=args.output.with_suffix(args.output.suffix+'.tmp');tmp.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8');tmp.replace(args.output)
    print(json.dumps({'status':report['status'],'weights':wmeta,'seasons':{y:{'profiles':s['profiles'],'mlb_matched':s['mlb_matched'],'fg_matched':s['fg_matched'],'missing_mlb':s['missing_mlb'],'extra_mlb_positive_pa_ids':s['extra_mlb_positive_pa_ids'],'unknown_terminal_events':s['unknown_terminal_events'],'all_metrics':{src:{k:{'n':v['paired_n'],'mae':v['mae'],'max':v['max_abs_error'],'within':v['within_tolerance']} for k,v in metrics.items()} for src,metrics in s['groups']['all'].items()}} for y,s in report['seasons'].items()}},indent=2));print(json.dumps({'scoring_reconciliation_status':report['scoring_reconciliation_status'],'scoring_ledger_verification':report['scoring_ledger_verification'],'count_discrepancies':report['count_discrepancies'][:30],'count_discrepancy_count':len(report['count_discrepancies'])},indent=2));print('Report:',args.output)
    if report['scoring_reconciliation_status']!='PASS':raise SystemExit(1)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--output',type=Path,default=Path('traditional_woba_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/traditional_woba_audit'));p.add_argument('--offline',action='store_true',help='Reuse saved MLB pages and Guts HTML');p.add_argument('--weights-csv',type=Path,help='Optional manually exported Guts table');run(p.parse_args())
if __name__=='__main__':main()
