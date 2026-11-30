"""Read-only paired comparison of current and measured-contact expected-stat policies."""
from __future__ import annotations
import argparse, json, sqlite3, statistics
from collections import Counter, defaultdict
from pathlib import Path
from app.services.hitter_stats import (compute, compute_legacy_expected, numeric, OFFICIAL_PA_EVENTS, WALKS, HBP,
    SAC_FLIES, SAC_BUNTS, CI, STRIKEOUTS, HITS, FG_WOBA_WEIGHTS)
from app.services.savant_expected import load_snapshot, KEYS, LIMITS
from app.services.pitch_families import pitch_family
from tools.sync_savant_expected import FIELDS

COL = {'xba':'estimated_ba_using_speedangle','xslg':'estimated_slg_using_speedangle','xwoba':'estimated_woba_using_speedangle'}
TB = {'single':1.,'double':2.,'triple':3.,'home_run':4.}

def compare(rows, year):
    current = compute_legacy_expected(rows, season=year)
    production = compute(rows, season=year)
    omitted = Counter(); removed = Counter()
    for r in rows:
        event = (r.get('events') or '').lower()
        if event not in OFFICIAL_PA_EVENTS or event in STRIKEOUTS: continue
        for key in KEYS:
            excluded = SAC_BUNTS|CI|WALKS|HBP|SAC_FLIES if key != 'xwoba' else SAC_BUNTS|CI|WALKS|HBP
            if event in excluded: continue
            v = numeric(r.get(COL[key]))
            if v is not None and 0 <= v <= LIMITS[key]: continue
            omitted[key] += 1
            if key == 'xba': weight = float(event in HITS)
            elif key == 'xslg': weight = TB.get(event,0.)
            else:
                actual = numeric(r.get('woba_value'))
                weight = actual if actual is not None and 0<=actual<=3 and (event not in HITS or actual>0) else FG_WOBA_WEIGHTS[year].get(event,0.)
            removed[key] += weight
    result = {}
    for key in KEYS:
        m = current['expected'][key]
        if omitted[key] != m['contact_actual_fallback']: raise ValueError(f'Fallback count mismatch {key}')
        den = m['denominator'] - omitted[key]
        if den < 0: raise ValueError('Negative denominator')
        num = m['numerator'] - removed[key]
        if num < -1e-6: raise ValueError('Negative adjusted numerator')
        result[key] = {'current':m['value'],'candidate':round(max(0.,num)/den,6) if den else None,
                       'current_denominator':m['denominator'],'candidate_denominator':den,'omitted':omitted[key]}
        actual = production['expected'][key]
        expected = result[key]['candidate']
        if actual['denominator'] != den or actual['contact_missing_omitted'] != omitted[key] or actual['contact_actual_fallback'] != 0:
            raise ValueError(f'Production denominator or omission mismatch {key}')
        if (expected is None) != (actual['value'] is None) or (expected is not None and abs(expected-actual['value']) > 1.1e-6):
            raise ValueError(f'Production candidate mismatch {key}: {expected} vs {actual["value"]}')
    return current['counts']['pa'], result

def summarize(records):
    paired = [r for r in records if r['current'] is not None and r['candidate'] is not None]
    def metrics(key):
        errors = [abs(r[key]-r['published']) for r in paired]
        return {'n':len(errors),'mae':round(statistics.mean(errors),6) if errors else None,
                'max_abs_error':round(max(errors),6) if errors else None,
                'within_003':sum(e<=.003000001 for e in errors),
                'over_010':sum(e>.010000001 for e in errors),
                'display_matches':sum(f'{r[key]:.3f}'==f'{r["published"]:.3f}' for r in paired)}
    return {'published_n':len(records),'current_available':sum(r['current'] is not None for r in records),
            'candidate_available':sum(r['candidate'] is not None for r in records),
            'current_paired':metrics('current'),'candidate_paired':metrics('candidate')}

def run(database, original, output):
    snapshot=load_snapshot()
    if not snapshot: raise ValueError('Run sync_savant_expected first')
    baseline=json.loads(original.read_text(encoding='utf-8'))
    for y in ('2025','2026'):
        if snapshot['seasons'][y]['sha256']!=baseline['sources'][y]['sha256']: raise ValueError('Snapshot differs from prior audit')
    records=defaultdict(list); coverage=defaultdict(Counter); losses=[]
    def track(year, scope, pid, name, label, results):
        for key,m in results.items():
            c=coverage[(year,scope,key)]; c['samples']+=1
            c['current_available']+=int(m['current'] is not None)
            c['candidate_available']+=int(m['candidate'] is not None)
            c['omitted_events']+=m['omitted']
            if m['current'] is not None and m['candidate'] is None:
                c['new_unavailable']+=1
                losses.append({'season':year,'scope':scope,'mlbam_id':pid,'player_name':name,'sample':label,'metric':key,**m})
    with sqlite3.connect(database.resolve(strict=True).as_uri()+'?mode=ro',uri=True) as conn:
        conn.row_factory=sqlite3.Row;conn.execute('PRAGMA query_only=ON')
        roster=conn.execute('SELECT h.mlb_id,h.season,p.player_name FROM hitter_seasons h JOIN players p ON p.mlb_id=h.mlb_id WHERE h.season IN (2025,2026) ORDER BY h.season,h.mlb_id').fetchall()
        if Counter(r['season'] for r in roster)!=Counter({2025:673,2026:662}): raise ValueError('Unexpected hitter registry')
        for pid,year,name in roster:
            rows=[dict(r) for r in conn.execute('SELECT '+','.join('p.'+k for k in FIELDS)+" FROM pitches p JOIN games g ON p.game_pk=g.game_pk WHERE p.batter_id=? AND g.season=? AND g.game_type='R' ORDER BY p.game_pk,p.at_bat_number,p.pitch_number",(pid,year))]
            pa,results=compare(rows,year); ref=snapshot['seasons'][str(year)]['players'].get(str(pid))
            if ref is None or pa!=ref['pa']: raise ValueError(f'PA mismatch {year}/{pid}')
            track(year,'season',pid,name,'all',results)
            for key,m in results.items():
                if ref[key] is not None: records[(year,key)].append({'mlbam_id':pid,'player_name':name,'pa':pa,'published':ref[key],**m})
            families=defaultdict(list)
            for r in rows: families[pitch_family(r['pitch_type'])].append(r)
            for label,group in families.items():
                _,metrics=compare(group,year);track(year,'pitch_family',pid,name,label,metrics)
    groups={}
    for (year,key),items in records.items():
        current_errors=[abs(r['current']-r['published']) for r in items if r['current'] is not None]
        check=baseline['calculated_vs_savant'][f'{year}/{key}']
        if len(current_errors)!=check['n'] or abs(max(current_errors)-check['max_abs_error'])>1e-6: raise ValueError(f'Original audit not reproduced {year}/{key}')
        qualified=[r for r in items if r['pa']>=100]
        material=[r for r in qualified if any(r[k] is not None and abs(r[k]-r['published'])>.010000001 for k in ('current','candidate'))]
        groups[f'{year}/{key}']={'all':summarize(items),'pa_100_plus':summarize(qualified),'material_pa_100_plus':material}
    report={'status':'EXPECTED_MEASURED_PRODUCTION_AUDIT_PASS','scope':'Read-only independent candidate arithmetic compared to installed production policy for every season and pitch family; paired season comparison, pitch-family availability only; no official filtered comparison. Candidate uses existing noncontact weights.','groups':groups,'coverage':{'/'.join(map(str,k)):dict(v) for k,v in coverage.items()},'new_unavailable_samples':losses}
    output.write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k!='new_unavailable_samples'},indent=2));print('Report:',output)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--database',type=Path,default=Path('instance/hitter_dashboard.sqlite3'));p.add_argument('--original',type=Path,default=Path('savant_expected_audit.json'));p.add_argument('--output',type=Path,default=Path('expected_missing_policy_audit.json'));a=p.parse_args();run(a.database,a.original,a.output)
if __name__=='__main__':main()
