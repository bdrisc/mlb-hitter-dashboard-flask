"""Published regular-season advanced swing means, separate from local measurements."""
from functools import lru_cache
from pathlib import Path
import json
import math

SNAPSHOT=Path(__file__).resolve().parents[1]/'research_data'/'savant_advanced_swing_seasons.json'
FIELDS={'attack_angle':'attack_angle','tilt':'swing_tilt','attack_direction':'attack_direction','contact_y':'avg_intercept_y_vs_batter'}
LIMITS={'attack_angle':(-181,181),'tilt':(-181,181),'attack_direction':(-181,181),'contact_y':(-200,200)}

@lru_cache(maxsize=2)
def _read(path,mtime,size):
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('schema_version')!=1 or data.get('scope')!='regular_season_all_batting_sides':
        raise ValueError('Invalid advanced swing snapshot')
    return data

def load_advanced_snapshot(path=None):
    path=Path(path or SNAPSHOT)
    try:st=path.stat()
    except FileNotFoundError:return None
    return _read(str(path),st.st_mtime_ns,st.st_size)

def validate_record(record):
    n=record['count']
    if type(n) is not int or n<1:raise ValueError('Invalid competitive count')
    for f,(lo,hi) in LIMITS.items():
        v=record[f]
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<v<hi:
            raise ValueError(f'Invalid advanced swing field: {f}')

def published_advanced(player_id,season,*,is_full_season,snapshot=None):
    if not is_full_season:return {'status':'not_applicable_filtered_scope'}
    payload=load_advanced_snapshot() if snapshot is None else snapshot
    if not payload:return {'status':'snapshot_unavailable'}
    source=payload.get('seasons',{}).get(str(season),{})
    record=source.get('players',{}).get(str(player_id))
    if not record:return {'status':'not_published'}
    if 'gameType=Regular&' not in source['source_url'] or 'batSide=&' not in source['source_url']:
        raise ValueError('Expected regular season, all batting sides')
    validate_record(record)
    return {'status':'published_full_season','source':'published_baseball_savant',
            'source_url':source['source_url'],'source_sha256':source['sha256'],
            'competitive_swings':record['count'],
            'metrics':{f:{'value':record[f],'source':'published_baseball_savant','denominator':None,
                          'note':'Published regular-season mean; metric-specific count not supplied.'} for f in FIELDS}}
