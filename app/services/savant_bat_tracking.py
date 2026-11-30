"""Frozen Savant regular-season bat tracking; never substitute into local denominators."""
from functools import lru_cache
from pathlib import Path
import json
import math

SNAPSHOT = Path(__file__).resolve().parents[1] / 'research_data' / 'savant_bat_tracking_seasons.json'
FILTER_KEYS = ('pitcher_hand','batter_side','count','zones','date_from','date_to','bucket','team','opponent','home_away')
LIMITS = {'bat_speed':(0,130),'fast_swing_rate':(0,1),'swing_length':(0,15),'competitive_swings':(1,10000)}

@lru_cache(maxsize=2)
def _load(path,mtime,size):
    payload=json.loads(Path(path).read_text(encoding='utf-8'))
    if payload.get('schema_version')!=1 or payload.get('scope')!='regular_season_batter':
        raise ValueError('Invalid Savant bat tracking snapshot schema/scope')
    return payload

def load_snapshot(path=None):
    path=Path(path or SNAPSHOT)
    try:st=path.stat()
    except FileNotFoundError:return None
    return _load(str(path),st.st_mtime_ns,st.st_size)

def full_scope(filters):
    return all(filters.get(k) is None for k in FILTER_KEYS)

def published_tracking(player_id,season,*,is_full_season,snapshot=None):
    if not is_full_season:return {'status':'not_applicable_filtered_scope'}
    payload=load_snapshot() if snapshot is None else snapshot
    if not payload:return {'status':'snapshot_unavailable'}
    source=payload.get('seasons',{}).get(str(season),{})
    record=source.get('players',{}).get(str(player_id))
    if not record:return {'status':'not_published'}
    if 'gameType=Regular&' not in source['source_url']:
        raise ValueError('Bat tracking source must explicitly request regular season')
    for k,(lo,hi) in LIMITS.items():
        v=record.get(k)
        if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not lo<=v<=hi:
            raise ValueError(f'Invalid published bat tracking field: {k}')
    n=record['competitive_swings']
    if int(n)!=n:raise ValueError('Invalid competitive swing count')
    def metric(v):
        return {'value':v,'numerator':None,'denominator':None,'status':'ok',
                'source':'published_baseball_savant',
                'note':'Baseball Savant published regular-season value; full season only.'}
    return {'status':'published_full_season','source':'published_baseball_savant',
            'source_url':source['source_url'],'source_sha256':source['sha256'],
            'competitive_swings':int(n),
            'metrics':{'avg_bat_speed':metric(record['bat_speed']),
                       'fast_swing_pct':metric(record['fast_swing_rate']),
                       'avg_swing_length':metric(record['swing_length'])}}
