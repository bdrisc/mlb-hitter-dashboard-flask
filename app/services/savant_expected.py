"""Offline, versioned Savant season snapshot. Never used for filtered samples."""
from __future__ import annotations
import json
from functools import lru_cache
from pathlib import Path
from app.services.hitter_stats import numeric

SNAPSHOT=Path(__file__).resolve().parents[1]/'research_data'/'savant_expected_seasons.json'
KEYS=('xba','xslg','xwoba')
LIMITS={'xba':1,'xslg':4,'xwoba':3}

@lru_cache(maxsize=2)
def _load(path,mtime,size):
    payload=json.loads(Path(path).read_text(encoding='utf-8'))
    if payload.get('schema_version')!=1 or payload.get('scope')!='regular_season_batter':
        raise ValueError('Invalid Savant expected snapshot schema/scope')
    return payload

def load_snapshot(path=None):
    path=Path(path or SNAPSHOT)
    try:st=path.stat()
    except FileNotFoundError:return None
    return _load(str(path),st.st_mtime_ns,st.st_size)

def apply_published_expected(stats,player_id,season,*,snapshot=None):
    """Call only for a full season. Keep calculated values as auditable metadata."""
    if not stats.get('counts',{}).get('pa'):return
    payload=load_snapshot() if snapshot is None else snapshot
    if not payload:return
    source=payload.get('seasons',{}).get(str(season),{})
    record=source.get('players',{}).get(str(player_id))
    if not record:return
    for key in KEYS:
        value=numeric(record.get(key))
        if value is None or not 0<=value<=LIMITS[key]:continue
        previous=stats['expected'][key]
        stats['expected'][key]={
            'value':value,'numerator':None,'denominator':None,'status':'ok',
            'source':'published_baseball_savant','source_url':source['source_url'],
            'source_sha256':source['sha256'],'source_pa':record.get('pa'),
            'local_pa':stats['counts']['pa'],'calculated':previous,
            'note':'Baseball Savant published regular-season value; full season only.'}
