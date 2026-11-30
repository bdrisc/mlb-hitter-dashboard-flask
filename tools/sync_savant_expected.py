"""Fetch official regular-season expected statistics; audit local calculations; no DB writes."""
from __future__ import annotations
import argparse,csv,hashlib,io,json,sqlite3,statistics
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
from urllib.request import Request,urlopen
from app.services.hitter_stats import compute,numeric
from app.services.savant_expected import SNAPSHOT,KEYS,LIMITS,apply_published_expected
from app.services.pitch_families import pitch_family

BASE='https://baseballsavant.mlb.com/leaderboard/expected_statistics'
FIELDS=('description','events','pitch_type','pitcher_throws','batter_side','is_bbe','zone','bb_type','launch_speed','launch_angle','launch_speed_angle','estimated_ba_using_speedangle','estimated_slg_using_speedangle','estimated_woba_using_speedangle','woba_value','woba_denom','bat_speed','swing_length')
COLS={'xba':'est_ba','xslg':'est_slg','xwoba':'est_woba'}

def source_url(year):
    return f'{BASE}?type=batter&year={year}&position=&team=&filterType=pa&min=0&csv=true'

def parse_csv(raw,year):
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    required={'player_id','pa',*COLS.values()}
    if not required.issubset(reader.fieldnames or []):raise ValueError(f'{year}: unexpected CSV columns: {reader.fieldnames}')
    players={}
    for row in reader:
        pid=str(int(row['player_id']));pa=int(row['pa'])
        if pid in players or int(pid)<=0 or pa<0:raise ValueError(f'{year}: duplicate/invalid player {pid}')
        if row.get('year') and int(row['year'])!=year:raise ValueError('Unexpected source year')
        values={}
        for k,col in COLS.items():
            val=numeric(row[col]);rawval=str(row[col] or '').strip()
            if val is None and rawval not in ('','--','—','-','null','NaN','nan','N/A'):raise ValueError(f'Invalid metric {pid} {col}: {rawval}')
            if val is not None and not 0<=val<=LIMITS[k]:raise ValueError(f'Out of range {pid} {col}')
            values[k]=val
        players[pid]={'pa':pa,**values}
    if len(players)<400:raise ValueError(f'{year}: only {len(players)} rows; refusing likely truncated leaderboard')
    return players

def atomic_json(path,payload):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(payload,indent=2,allow_nan=False),encoding='utf-8');tmp.replace(path)

def run(database,output,source_dir,csv_dir=None):
    source_dir.mkdir(parents=True,exist_ok=True)
    payload={'schema_version':1,'scope':'regular_season_batter','retrieved_at':datetime.now(timezone.utc).isoformat(),'seasons':{}}
    for year in (2025,2026):
        url=source_url(year);filename=f'savant_expected_{year}.csv'
        if csv_dir:raw=(csv_dir/filename).read_bytes()
        else:
            print(f'Downloading Savant expected statistics: {year}',flush=True)
            with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'text/csv'}),timeout=90) as response:raw=response.read(10_000_001)
        if len(raw)>10_000_000:raise ValueError('Unexpectedly large source')
        players=parse_csv(raw,year)
        (source_dir/filename).write_bytes(raw)
        payload['seasons'][str(year)]={'source_url':url,'sha256':hashlib.sha256(raw).hexdigest(),'players':players}
    counters=defaultdict(Counter);errors=defaultdict(list);examples=[];missing=[];pa_diffs=[]
    with sqlite3.connect(database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        game_counts=dict(conn.execute("SELECT season, COUNT(*) FROM games WHERE game_type='R' GROUP BY season"))
        if game_counts!={2025:2430,2026:2429}:raise ValueError('Unexpected regular-season game coverage')
        pitch_counts=dict(conn.execute("SELECT g.season, COUNT(*) FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.game_type='R' GROUP BY g.season"))
        if pitch_counts!={2025:712528,2026:716792}:raise ValueError('Unexpected regular-season pitch coverage')
        roster=conn.execute('SELECT mlb_id,season FROM hitter_seasons WHERE season IN (2025,2026) ORDER BY season,mlb_id').fetchall()
        if Counter(r['season'] for r in roster)!=Counter({2025:673,2026:662}):raise ValueError('Unexpected hitter registry; use certified local hitter DB')
        for pid,year in roster:
            yr=str(year);c=counters[yr];c['profiles']+=1
            rows=[dict(r) for r in conn.execute('SELECT '+','.join('p.'+k for k in FIELDS)+' FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE p.batter_id=? AND g.season=? AND g.game_type=\'R\' ORDER BY p.game_pk,p.at_bat_number,p.pitch_number',(pid,year))]
            computed=compute(rows,season=year);record=payload['seasons'][yr]['players'].get(str(pid));groups=defaultdict(list)
            for r in rows:groups[pitch_family(r['pitch_type'])].append(r)
            if record:
                c['published_player_matches']+=1
                if computed['counts']['pa']!=record['pa']:
                    c['pa_mismatches']+=1;pa_diffs.append({'season':year,'mlbam_id':pid,'local':computed['counts']['pa'],'savant':record['pa']})
            for key,m in computed['expected'].items():
                c[key+'_contact_fallback_events']+=m['contact_actual_fallback']
                c[key+'_contact_omitted_events']+=m['contact_missing_omitted']
                c[key+'_noncontact_weight_fallback_events']+=m['noncontact_weight_fallback']
                if m['value'] is not None:c[key+'_calculated_available']+=1
                if record and record[key] is not None:
                    c[key+'_published_available']+=1
                    if m['value'] is not None:errors[(yr,key)].append(abs(m['value']-record[key]))
                else:missing.append({'season':year,'mlbam_id':pid,'metric':key,'pa':computed['counts']['pa'],'calculated':m['value']})
            for group in groups.values():
                c['pitch_family_samples']+=1
                for key,m in compute(group,season=year)['expected'].items():
                    if m['denominator']:
                        c[key+'_family_eligible']+=1
                        if m['value'] is None:raise AssertionError(f'Eligible group metric missing: {pid} {year} {key}')
                        c[key+'_family_available']+=1
            before={k:m['value'] for k,m in computed['expected'].items()}
            apply_published_expected(computed,pid,year,snapshot=payload)
            for key,m in computed['expected'].items():
                if record and record[key] is not None and computed['counts']['pa'] and m['value']!=record[key]:raise AssertionError('Published value mismatch')
            if pid in (592450,660271,665742,663728) or (len(rows)==1932 and computed['counts']['pa']==492):
                examples.append({'season':year,'mlbam_id':pid,'pa':computed['counts']['pa'],'calculated':before,'display':{k:m['value'] for k,m in computed['expected'].items()},'savant':record})
    for year,c in counters.items():
        if c['published_player_matches']<.90*c['profiles']:raise ValueError(f'{year}: insufficient Savant player coverage')
    report={'status':'SAVANT_EXPECTED_SYNC_PASS','scope':'Full-season values from official leaderboard; filters use local terminal-event arithmetic; unmeasured contact excluded from numerator and denominator, not an official Savant split; database read-only','sources':{y:{k:v for k,v in d.items() if k!='players'} for y,d in payload['seasons'].items()},'counts':dict(counters),'calculated_vs_savant':{f'{y}/{k}':{'n':len(v),'mae':round(statistics.mean(v),6),'max_abs_error':round(max(v),6),'within_003':sum(x<=.003000001 for x in v)} for (y,k),v in errors.items()},'missing_published':missing,'pa_mismatches':pa_diffs,'examples':examples}
    atomic_json(SNAPSHOT,payload);atomic_json(output,report)
    print(json.dumps({k:v for k,v in report.items() if k not in ('missing_published','pa_mismatches')},indent=2));print('Report:',output)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--output',type=Path,default=Path('savant_expected_audit.json'));p.add_argument('--source-dir',type=Path,default=Path('data/cache/savant_expected'));p.add_argument('--csv-dir',type=Path,help='Use saved official CSVs instead of downloading');a=p.parse_args();run(a.database,a.output,a.source_dir,a.csv_dir)
if __name__=='__main__':main()
