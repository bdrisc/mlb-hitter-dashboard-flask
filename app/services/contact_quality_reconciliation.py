"""Read-only historical Statcast contact classification snapshot, separate from pitch tracking.

Only contact metrics and contact charts consume the returned view. Do not feed
refreshed EV/LA into frozen research, expected outcomes or competitive swings.
"""
from functools import lru_cache
from pathlib import Path
import gzip,json
from app.services.statcast_definitions import IN_PLAY

SNAPSHOT=Path(__file__).resolve().parents[2]/'data/reference/contact_quality_reconciliation.json.gz'
KEYS=('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')
FIELDS=('bb_type','launch_speed','launch_angle','launch_speed_angle')

def key(row):return tuple(row.get(k) for k in KEYS)

@lru_cache(maxsize=1)
def load_snapshot():
    with gzip.open(SNAPSHOT,'rt',encoding='utf-8') as f: data=json.load(f)
    if data['version']!=1 or set(data['seasons'])!={'2025','2026'}:raise ValueError('Invalid contact snapshot version/scope')
    return data

@lru_cache(maxsize=2)
def index(season):
    s=load_snapshot()['seasons'][str(season)]
    changes={tuple(c['key']):c for c in s['changes']}
    bunts={tuple(k) for k in s['bunt_keys']}; sweets={tuple(k) for k in s['sweet_keys']}
    if len(changes)!=len(s['changes']) or len(bunts)!=s['source_counts']['bunt'] or len(sweets)!=s['source_counts']['sweet']:raise ValueError('Duplicate contact snapshot keys')
    return frozenset(s['games']),changes,bunts,sweets

def contact_view(row,season,*,legacy=False):
    raw_bbe=bool(row.get('is_bbe')) or str(row.get('description') or '').lower() in IN_PLAY
    if legacy:return dict(row,_contact_bunt=False,_contact_sweet=None,_contact_source='legacy') if raw_bbe else None
    games,changes,bunts,sweets=index(season)
    k=key(row); audited=k[0] in games and all(v is not None for v in k)
    if not audited:
        # Synthetic/new unaudited rows: explicit descriptive approximation,
        # never assert source certification. No invented high precision flags.
        if not raw_bbe or row.get('events')=='catcher_interf':return None
        return dict(row,_contact_bunt=row.get('events') in ('sac_bunt','sac_bunt_double_play'),_contact_sweet=None,_contact_source='local_approximation')
    c=changes.get(k)
    out=row
    if c is not None:
        if 'changes' in c:
            if not raw_bbe:raise ValueError('Contact source expected BBE: '+str(k))
            for f,(old,new) in c['changes'].items():
                if row.get(f)!=old:raise ValueError('Contact source field mismatch: '+str((k,f)))
            out={**row,**{f:pair[1] for f,pair in c['changes'].items()}}
        elif c['source'] is None:
            if not raw_bbe or (row.get('_raw_events',row.get('events'))!='catcher_interf'):raise ValueError('Contact exclusion mismatch: '+str(k))
            for f in FIELDS:
                if row.get(f)!=c['local'][f]:raise ValueError('Contact exclusion field mismatch: '+str((k,f)))
            return None
        else:
            # Campbell batter interference: Savant BBE flag, not a physical hit.
            if raw_bbe or row.get('description')!='swinging_strike' or row.get('events')!='field_out':raise ValueError('Contact inclusion mismatch: '+str(k))
            out={**row,**{f:c['source'][f] for f in FIELDS}}
    elif not raw_bbe:return None
    elif row.get('_raw_events',row.get('events'))=='catcher_interf':raise ValueError('Unreconciled catcher interference: '+str(k))
    return dict(out,_contact_bunt=k in bunts,_contact_sweet=k in sweets,_contact_source='savant_event_snapshot')
