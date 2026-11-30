"""Reference checks used by comprehensive API audit; historical replay stays frozen."""
import hashlib,json,math
from pathlib import Path

FIELDS=('attack_angle','tilt','attack_direction','contact_x','contact_y')
REPORT_SHA='d53bcf9edd5491b56296b71ef61fd39989e3806c40be5b0178b31434ae9e74f8'

def load_reference(path):
    raw=Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=REPORT_SHA:raise ValueError('Advanced swing baseline report hash mismatch')
    data=json.loads(raw)
    if data['internal_failure_count'] or data['errors']:raise ValueError('Advanced baseline not clean')
    return {int(y):s['player_profiles'] for y,s in data['seasons'].items()}

def compare_summary(summary,profile):
    problems=[]
    if profile is None:
        if summary['pitches']!=0:problems.append('unexpected nonempty side')
        return problems
    diag=profile['diagnostics']
    if any(summary[k]!=diag[d] for k,d in [('pitches','pitches'),('swings','swings'),('competitive_swings','competitive')]):problems.append('sample counts')
    for f in FIELDS:
        expected=profile['candidates']['competitive'][f];m=summary['metrics'][f];v=m['value'];e=expected['value']
        if m['included']!=expected['n'] or (v is None)!=(e is None) or (e is not None and abs(v-e)>.00005001):problems.append(f)
    return problems

def population_errors(tracking):
    problems=[]
    for s in [tracking['overall'],*tracking['monthly'],*tracking['vs_pitcher_hand'].values(),*tracking['batting_side'].values()]:
        n=s['competitive_swings']
        for f in FIELDS:
            m=s['metrics'][f];v=m['value'];inc=m.get('included');coverage=m.get('competitive_coverage')
            if (type(inc) is not int or not 0<=inc<=min(n,m['measured']) or m.get('population')!='measured_competitive_swings' or (v is None)!=(inc==0) or (v is not None and not math.isfinite(v)) or coverage!=(round(inc/n,6) if n else None)):
                problems.append(f)
    return problems
