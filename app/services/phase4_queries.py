"""Read-only single-hitter chart source, Phase 3 filter and bucket parity."""
from sqlalchemy import select
from flask import current_app
from time import monotonic
from threading import Lock
from app.services.league_zone_reference import reference_query
from app.extensions import db
from app.models import Game, Pitch, Player, HitterSeason
from app.services.phase3_analysis import _selected, bucket_key, bucket_available
from app.services.phase4_visuals import create_visuals
from app.services.traditional_scoring import correct_rows

FIELDS=(
 'game_pk','batter_id','pitcher_id',
 'pitch_type','release_speed','description','events','is_bbe','pitcher_throws','batter_side',
 'balls','strikes','zone','plate_x','plate_z','sz_top','sz_bot','hc_x','hc_y','launch_speed',
 'launch_angle','launch_speed_angle','bb_type','at_bat_number','pitch_number',
 'inning_half','estimated_woba_using_speedangle',
)

# Only 26 league cells per season. Cache per Flask app for 15 minutes.
# Set LEAGUE_ZONE_REFERENCE_CACHE_SECONDS=0 in Flask config to bypass.
# No persisted data, schema changes or model inputs.
_reference_lock = Lock()

def league_reference(season):
    public = current_app.extensions.get("public_hitter_snapshot")
    if public is not None:
        if season != 2026:
            raise ValueError("Public zone reference only supports 2026")
        return public["zone_reference"]
    with _reference_lock:
        cache = current_app.extensions.setdefault('hitter_league_zone_reference', {})
        prior = cache.get(season)
        ttl = current_app.config.get('LEAGUE_ZONE_REFERENCE_CACHE_SECONDS', 900)
        if prior and monotonic()-prior[0] < ttl:
            return prior[1]
        data = {(r.batter_side, r.zone): {'pitches':int(r.pitches), 'swings':int(r.swings), 'whiffs':int(r.whiffs)}
                for r in db.session.execute(reference_query(Pitch.__table__, Game.__table__, season))}
        if ttl > 0:
            cache[season] = (monotonic(), data)
        return data


def get_phase4_visuals(mlbam_id, season, filters):
    player=db.session.get(Player,mlbam_id)
    if player is None or db.session.get(HitterSeason,(mlbam_id,season)) is None:
        return None
    cols=[getattr(Pitch,k) for k in FIELDS]+[Game.game_date,Game.home_team,Game.away_team]
    q=(select(*cols).join(Game,Game.game_pk==Pitch.game_pk)
       .where(Pitch.batter_id==mlbam_id,Game.season==season)
       .order_by(Game.game_date,Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number))
    rows=correct_rows([dict(r) for r in db.session.execute(q).mappings()],season)
    if filters['bucket'] is not None:
        base=[r for r in rows if _selected(r,filters)]
        if not bucket_available(rows,base,filters):
            raise ValueError('Unknown or unavailable pitch group for selected sample')
    result=create_visuals(rows,season,filters,league_reference=league_reference(season))
    result['player']={'mlbam_id':mlbam_id,'name':player.player_name or f'MLB {mlbam_id}'}
    return result
