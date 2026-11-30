"""Read-only audit of largest calculated-versus-published expected-stat errors."""
from __future__ import annotations
import argparse, json, sqlite3, hashlib
from collections import Counter, defaultdict
from pathlib import Path
from app.services.hitter_stats import compute_legacy_expected as compute, numeric, OFFICIAL_PA_EVENTS, WALKS, HBP, SAC_FLIES, SAC_BUNTS, CI, STRIKEOUTS
from app.services.savant_expected import load_snapshot, KEYS
from tools.sync_savant_expected import FIELDS


def run(database, output, original, top):
    source = load_snapshot()
    if not source:
        raise ValueError('Run sync_savant_expected first')
    baseline = json.loads(original.read_text(encoding='utf-8'))
    for year in ('2025','2026'):
        if source['seasons'][year]['sha256'] != baseline['sources'][year]['sha256']:
            raise ValueError('Snapshot and audit source hashes differ')
    differences = defaultdict(list)
    with sqlite3.connect(database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        roster = conn.execute('SELECT h.mlb_id,h.season,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season IN (2025,2026) ORDER BY h.season,h.mlb_id').fetchall()
        if Counter(r['season'] for r in roster) != Counter({2025:673,2026:662}):
            raise ValueError('Unexpected hitter registry')
        def rows_for(pid,year):
            return [dict(r) for r in conn.execute('SELECT p.game_pk,p.at_bat_number,p.pitch_number,'+','.join('p.'+k for k in FIELDS)+" FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=? AND g.game_type='R' ORDER BY p.game_pk,p.at_bat_number,p.pitch_number",(pid,year))]
        for pid,year,name in roster:
            record=source['seasons'][str(year)]['players'].get(str(pid))
            if record is None:raise ValueError(f'Unmatched player {year}/{pid}')
            result=compute(rows_for(pid,year),season=year)
            if result['counts']['pa']!=record['pa']:raise ValueError(f'PA mismatch {year}/{pid}')
            for key in KEYS:
                metric=result['expected'][key]; value=metric['value']; ref=record[key]
                if value is None or ref is None:continue
                differences[(year,key)].append({'mlbam_id':pid,'player_name':name,'pa':record['pa'],'calculated':value,'published':ref,'absolute_error':round(abs(value-ref),9),'denominator':metric['denominator'],'contact_fallback':metric['contact_actual_fallback'],'noncontact_weight_fallback':metric['noncontact_weight_fallback']})
        report={}
        for (year,key), records in differences.items():
            records.sort(key=lambda r:(-r['absolute_error'],r['mlbam_id']))
            check=baseline['calculated_vs_savant'][f'{year}/{key}']
            if len(records)!=check['n'] or abs(records[0]['absolute_error']-check['max_abs_error'])>0.000001:
                raise ValueError(f'Original audit not reproduced {year}/{key}')
            for record in records[:top]:
                events=[r for r in rows_for(record['mlbam_id'],year) if r['events'] in OFFICIAL_PA_EVENTS]
                record['event_counts']=dict(Counter(r['events'] for r in events))
                record['terminal_rows']=[]
                col={'xba':'estimated_ba_using_speedangle','xslg':'estimated_slg_using_speedangle','xwoba':'estimated_woba_using_speedangle'}[key]
                for r in events:
                    ev=r['events']; val=numeric(r[col]); actual=numeric(r['woba_value']); limit={'xba':1,'xslg':4,'xwoba':3}[key]
                    if key=='xwoba':
                        eligible=ev not in SAC_BUNTS|CI|{'intent_walk'}
                        fallback=eligible and ev not in STRIKEOUTS and (not ((actual is not None and 0<actual<=3) or (val is not None and 0<val<=3)) if ev in HBP|{'walk'} else val is None or not 0<=val<=limit)
                    else:
                        eligible=ev not in WALKS|HBP|SAC_FLIES|SAC_BUNTS|CI
                        fallback=eligible and ev not in STRIKEOUTS and (val is None or not 0<=val<=limit)
                    if record['pa']<=10 or fallback:
                        record['terminal_rows'].append({k:r[k] for k in ('game_pk','at_bat_number','pitch_number','events','description','pitch_type','launch_speed','launch_angle','woba_value','woba_denom',col)}|{'eligible':eligible,'fallback':fallback})
            report[f'{year}/{key}']={'n':len(records),'max_abs_error':records[0]['absolute_error'],'over_010':sum(r['absolute_error']>.01 for r in records),'over_010_pa_100_plus':sum(r['absolute_error']>.01 and r['pa']>=100 for r in records),'top':records[:top]}
    payload={'status':'EXPECTED_OUTLIER_AUDIT_PASS','scope':'Read-only; existing official snapshot; original audit counts and maximum errors reproduced; no changes to estimates','groups':report}
    output.write_text(json.dumps(payload,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps({'status':payload['status'],'groups':{k:{**{a:b for a,b in v.items() if a!='top'},'largest':{a:b for a,b in v['top'][0].items() if a!='terminal_rows'}} for k,v in report.items()},'report':str(output)},indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--original',type=Path,default=Path('savant_expected_audit.json'));p.add_argument('--output',type=Path,default=Path('expected_outlier_audit.json'));p.add_argument('--top',type=int,default=5);a=p.parse_args()
    if a.top<1 or a.top>20:p.error('--top must be 1–20')
    run(a.database,a.output,a.original,a.top)
if __name__=='__main__':main()
