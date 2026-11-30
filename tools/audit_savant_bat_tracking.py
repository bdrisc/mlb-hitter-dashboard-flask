"""Compare installed competitive-swing metrics to official season CSVs, read-only DB."""
from __future__ import annotations
import argparse,csv,hashlib,io,json,sqlite3,statistics,math
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from app.services.competitive_swings import competitive_swings,valid_number

KEYS={'bat_speed':'avg_bat_speed','fast_swing_rate':'hard_swing_rate','swing_length':'swing_length','competitive_swings':'swings_competitive'}
THRESHOLDS={'bat_speed':.25,'fast_swing_rate':.01,'swing_length':.10,'competitive_swings':5}
YEARS=(2025,2026)

def scope_diagnostic(records, prior_records=()):
    previous={r['mlbam_id']:r for r in prior_records}
    over=[r for r in records if r['published']['competitive_swings'] is not None and r['published']['competitive_swings']>r['local']['measured_swings']]
    changes=[]
    for r in records:
        p=previous.get(r['mlbam_id'])
        if p is None:continue
        old=p['published']['competitive_swings']; now=r['published']['competitive_swings']
        if old is not None and now is not None:
            changes.append((now-old,r,old,now))
    return {
        'published_competitive_exceeds_local_measured':len(over),
        'exceeds_local_measured_examples':[{'mlbam_id':r['mlbam_id'],'name':r['name'],'local_measured':r['local']['measured_swings'],'published_competitive':r['published']['competitive_swings']} for r in sorted(over,key=lambda r:r['published']['competitive_swings']-r['local']['measured_swings'],reverse=True)[:10]],
        'previous_source_comparison':{
            'matched_counts':len(changes),
            'published_count_lower':sum(c[0]<0 for c in changes),
            'published_count_higher':sum(c[0]>0 for c in changes),
            'published_count_unchanged':sum(c[0]==0 for c in changes),
            'largest_changes':[{'mlbam_id':r['mlbam_id'],'name':r['name'],'previous':old,'regular':now,'difference':delta} for delta,r,old,now in sorted(changes,key=lambda c:abs(c[0]),reverse=True)[:10]]
        }
    }


def url(year):
    return 'https://baseballsavant.mlb.com/leaderboard/bat-tracking?'+urlencode(dict(type='batter',year=year,seasonStart=year,seasonEnd=year,gameType='Regular',minSwings=1,minGroupSwings=1,team='',csv='true'))

def parse(raw,year,rate_unit):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    required={'id',*KEYS.values()}
    if not required.issubset(reader.fieldnames or []):raise ValueError(f'Unexpected CSV fields: {reader.fieldnames}')
    result={}
    for row in reader:
        if row.get('year') and int(row['year'])!=year:raise ValueError('Unexpected year')
        pid=int(row['id'])
        if pid<=0 or pid in result:raise ValueError(f'Invalid or duplicate ID: {pid}')
        record={}
        for key,col in KEYS.items():
            val=(row[col] or '').strip()
            if val in ('','--','—','-','null','NaN','nan','N/A'):record[key]=None;continue
            pct=val.endswith('%');v=float(val.rstrip('%'))
            if key=='fast_swing_rate' and (pct or rate_unit=='percent'):v/=100
            limits={'bat_speed':(0,130),'fast_swing_rate':(0,1),'swing_length':(0,15),'competitive_swings':(0,10000)}
            lo,hi=limits[key]
            if not math.isfinite(v) or not lo<=v<=hi or (key=='competitive_swings' and v!=int(v)):raise ValueError(f'Invalid {key} {val} for {pid}; check --rate-unit')
            record[key]=v
        result[pid]=record
    if len(result)<400:raise ValueError(f'{year}: only {len(result)} source rows; verify minimum swings and season parameters')
    return result,list(reader.fieldnames)

def calculate(rows):
    measured,chosen=competitive_swings(rows)
    speed=[v for _,v in chosen];length=[v for row,_ in chosen if (v:=valid_number(row.get('swing_length'),0,15)) is not None]
    return {'bat_speed':round(statistics.mean(speed),3) if speed else None,'fast_swing_rate':round(sum(s>=75 for s in speed)/len(speed),6) if speed else None,'swing_length':round(statistics.mean(length),3) if length else None,'competitive_swings':len(speed),'measured_swings':len(measured),'length_measured':len(length)}

def summarize(records,key):
    pairs=[r for r in records if r['local'][key] is not None and r['published'][key] is not None]
    errors=[(r['local'][key]-r['published'][key],r) for r in pairs]
    vals=[e for e,_ in errors];p=1 if key in ('bat_speed','swing_length') else 0 if key=='competitive_swings' else 3
    return {'paired_n':len(vals),'mae':round(statistics.mean(map(abs,vals)),6) if vals else None,'bias':round(statistics.mean(vals),6) if vals else None,'max_abs_error':round(max(map(abs,vals)),6) if vals else None,'within_tolerance':sum(abs(v)<=THRESHOLDS[key]+1e-9 for v in vals),'tolerance':THRESHOLDS[key],'rounded_matches':sum(round(r['local'][key],p)==round(r['published'][key],p) for r in pairs),'rounding_decimals':p,'largest':[{'mlbam_id':r['mlbam_id'],'name':r['name'],'local':r['local'][key],'published':r['published'][key],'difference':round(e,6),'local_competitive':r['local']['competitive_swings'],'published_competitive':r['published']['competitive_swings'],'measured_swings':r['local']['measured_swings']} for e,r in sorted(errors,key=lambda er:abs(er[0]),reverse=True)[:10]]}

def run(a):
    if a.previous_report and a.output.resolve()==a.previous_report.resolve():raise ValueError('Output must not overwrite previous report')
    if a.source_dir.resolve()==Path('data/cache/savant_bat_tracking').resolve():raise ValueError('Use separate regular-season source directory')
    a.source_dir.mkdir(parents=True,exist_ok=True)
    sources={};official={}
    prior=json.loads(a.previous_report.read_text(encoding='utf-8')) if a.previous_report else None
    if prior is not None:
        if prior.get('status')!='SAVANT_BAT_TRACKING_AUDIT_COMPLETE':raise ValueError('Unexpected previous audit status')
        for year in YEARS:
            if 'gameType=R&' not in (prior['sources'][str(year)].get('source_url') or ''):
                raise ValueError('Previous report must be the original gameType=R comparison')

    for year in YEARS:
        filename=f'savant_bat_tracking_{year}.csv';source_url=url(year)
        if a.csv_dir:raw=(a.csv_dir/filename).read_bytes()
        else:
            print(f'Downloading Savant bat tracking: {year}',flush=True)
            with urlopen(Request(source_url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/csv'}),timeout=90) as response:raw=response.read(10_000_001)
        if len(raw)>10_000_000:raise ValueError('Unexpected CSV size')
        official[year],fields=parse(raw,year,a.rate_unit)
        (a.source_dir/filename).write_bytes(raw)
        sources[str(year)]={'source_url':source_url if not a.csv_dir else None,'sha256':hashlib.sha256(raw).hexdigest(),'columns':fields,'rows':len(official[year]),'rate_unit':a.rate_unit,'input':'saved CSV' if a.csv_dir else 'download'}
    report={'status':'SAVANT_BAT_TRACKING_AUDIT_COMPLETE','scope':'Read-only comparison with explicit gameType=Regular request; source-scope change is compared against the original R request when supplied. No independent source game-level certification, official filtered validation or app changes. Fast swing rates are fractions.','sources':sources,'seasons':{}}
    with sqlite3.connect(a.database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        game_counts=dict(conn.execute("SELECT season,COUNT(*) FROM games WHERE game_type='R' GROUP BY season"))
        if game_counts!={2025:2430,2026:2429}:raise ValueError(f'Unexpected game counts {game_counts}')
        pitch_counts=dict(conn.execute("SELECT g.season,COUNT(*) FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE g.game_type='R' GROUP BY g.season"))
        if pitch_counts!={2025:712528,2026:716792}:raise ValueError(f'Unexpected pitch counts {pitch_counts}')
        for year in YEARS:
            records=[];missing=[];ids=set();local_tracked=0
            registry=conn.execute('SELECT h.mlb_id,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season=? ORDER BY h.mlb_id',(year,)).fetchall()
            if len(registry)!={2025:673,2026:662}[year]:raise ValueError('Unexpected registry size')
            for pid,name in registry:
                ids.add(pid)
                rows=[dict(r) for r in conn.execute("SELECT p.description,p.bat_speed,p.swing_length,p.launch_speed,p.is_bbe FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=? AND g.game_type='R' ORDER BY p.game_pk,p.at_bat_number,p.pitch_number",(pid,year))]
                local=calculate(rows);local_tracked+=bool(local['measured_swings']);pub=official[year].get(pid)
                if pub is None:missing.append({'mlbam_id':pid,'name':name,'local':local});continue
                records.append({'mlbam_id':pid,'name':name,'local':local,'published':pub})
            if len(records)<400:raise ValueError('Insufficient matched source players')
            report['seasons'][str(year)]={'profiles':len(registry),'local_tracked':local_tracked,'matched':len(records),'missing_published':missing,'source_ids_not_in_registry':sorted(set(official[year])-ids),'groups':{'all':{k:summarize(records,k) for k in KEYS},'100_plus_published_competitive_swings':{k:summarize([r for r in records if (r['published']['competitive_swings'] or 0)>=100],k) for k in KEYS}},'records':records,'scope_diagnostic':scope_diagnostic(records,prior['seasons'][str(year)]['records'] if prior else [])}
    a.output.parent.mkdir(parents=True,exist_ok=True);tmp=a.output.with_suffix(a.output.suffix+'.tmp');tmp.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8');tmp.replace(a.output)
    print(json.dumps({'status':report['status'],'sources':sources,'seasons':{y:{'profiles':s['profiles'],'matched':s['matched'],'local_tracked':s['local_tracked'],'scope_diagnostic':s['scope_diagnostic'],'missing_published':len(s['missing_published']),'groups':{g:{k:{m:v for m,v in d.items() if m!='largest'} for k,d in metrics.items()} for g,metrics in s['groups'].items()}} for y,s in report['seasons'].items()}},indent=2));print('Report:',a.output)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--output',type=Path,default=Path('savant_bat_tracking_regular_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/savant_bat_tracking_regular'));p.add_argument('--csv-dir',type=Path,help='Supply independently verified regular-season CSVs');p.add_argument('--previous-report',type=Path,help='Original gameType=R JSON report for scope comparison');p.add_argument('--rate-unit',choices=('fraction','percent'),default='fraction',help='Units for bare numeric hard_swing_rate values; explicit %% suffix always treated as percent');run(p.parse_args())
if __name__=='__main__':main()
