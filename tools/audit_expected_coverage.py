"""Read-only diagnostic for current expected-stat withholding. No refit or repair."""
from __future__ import annotations
import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from app.services.hitter_stats import (compute, numeric, OFFICIAL_PA_EVENTS, WALKS,
    HBP, SAC_FLIES, SAC_BUNTS, CI, IN_PLAY, EXCLUDED_PA_EVENTS)
from app.services.pitch_families import pitch_family

FIELDS = ('description','events','pitch_type','pitcher_throws','batter_side','is_bbe','zone',
    'bb_type','launch_speed','launch_angle','launch_speed_angle','estimated_ba_using_speedangle',
    'estimated_slg_using_speedangle','estimated_woba_using_speedangle','woba_denom','bat_speed','swing_length',
    'game_pk','at_bat_number','pitch_number','pitcher_id','batter_id','woba_value')

def reasons(row):
    event=(row.get('events') or '').lower()
    bbe=(row.get('description') or '').lower() in IN_PLAY or bool(row.get('is_bbe'))
    out=[]
    if event and event not in OFFICIAL_PA_EVENTS and event not in EXCLUDED_PA_EVENTS:
        out.append('unknown_terminal_event')
    if bbe and event in OFFICIAL_PA_EVENTS and event not in WALKS|HBP|SAC_FLIES|SAC_BUNTS|CI:
        for k in ('estimated_ba_using_speedangle','estimated_slg_using_speedangle'):
            if numeric(row.get(k)) is None:out.append('missing_'+k)
    if event in OFFICIAL_PA_EVENTS and event not in SAC_BUNTS|CI|{'intent_walk'}:
        if numeric(row.get('estimated_woba_using_speedangle')) is None:out.append('missing_estimated_woba_using_speedangle')
        wd=numeric(row.get('woba_denom'))
        if wd is None or wd<=0:out.append('missing_or_nonpositive_woba_denom')
    return out

def summarize(rows,year):
    s=compute(rows,season=year)
    return {'pitches':len(rows),'pa':s['counts']['pa'],'ab':s['counts']['ab'],'bbe':s['counts']['bbe'],
        'expected':s['expected'],'review_flags':s['review_flags'],
        'woba_denominator':s['denominators']['woba_denominator'],
        'source_expected_denominator':s['denominators']['full_expected_woba_source_denominator']}

def run(path, hitter_id=None, season=None):
    path=path.resolve(strict=True)
    if not path.is_file():raise ValueError('Expected a local SQLite file')
    uri=path.as_uri()+'?mode=ro'
    with sqlite3.connect(uri,uri=True) as db:
        db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON')
        roster=db.execute('SELECT h.mlb_id,h.season,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season IN (2025,2026) ORDER BY h.season,h.mlb_id').fetchall()
        counters=defaultdict(Counter);event_reasons=defaultdict(Counter);details=[];example_matches=[]
        for pid,year,name in roster:
            if hitter_id is not None and pid!=hitter_id:continue
            if season is not None and year!=season:continue
            rows=[dict(r) for r in db.execute('SELECT '+','.join('p.'+k for k in FIELDS)+' FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=? ORDER BY p.game_pk,p.at_bat_number,p.pitch_number',(pid,year))]
            full=summarize(rows,year); c=counters[str(year)];c['profiles']+=1
            groups=defaultdict(list)
            for r in rows:
                groups[pitch_family(r['pitch_type'])].append(r)
                for reason in reasons(r):event_reasons[str(year)][reason+' | '+str(r.get('events'))]+=1
            splits={k:summarize(v,year) for k,v in groups.items()}
            for label,s in [('profile',full),*[('family',v) for v in splits.values()]]:
                c[label+'_samples']+=1
                for k,m in s['expected'].items():
                    category='no_denominator' if not m['denominator'] else m['status']
                    c[f'{label}_{k}_{category}']+=1
            match=full['pitches']==1932 and full['pa']==492
            if match:example_matches.append({'mlbam_id':pid,'season':year,'name':name})
            if match or hitter_id is not None:
                problems=[{**{k:r[k] for k in ('game_pk','at_bat_number','pitch_number','pitch_type','description','events','is_bbe','launch_speed','launch_angle','estimated_ba_using_speedangle','estimated_slg_using_speedangle','estimated_woba_using_speedangle','woba_denom','woba_value')},'reasons':reasons(r)} for r in rows if reasons(r)]
                details.append({'mlbam_id':pid,'season':year,'name':name,'full':full,'pitch_families':splits,'problem_rows':problems})
        return {'status':'EXPECTED_COVERAGE_DIAGNOSTIC_COMPLETE','scope':'Local SQLite read-only; current implementation; full seasons and pitch families, not all filter combinations; no source backfill','counts':dict(counters),'reasons_by_terminal_event':dict(event_reasons),'example_matches_1932_pitches_492_pa':example_matches,'details':details}

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--hitter-id',type=int);p.add_argument('--season',type=int,choices=[2025,2026]);p.add_argument('--output',type=Path,default=Path('expected_coverage_audit.json'));a=p.parse_args()
    result=run(a.database,a.hitter_id,a.season);a.output.write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in result.items() if k!='details'},indent=2));print('Report:',a.output)
if __name__=='__main__':main()
