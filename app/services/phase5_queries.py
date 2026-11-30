"""Read-only Phase 5 hitter mechanics query. Model row is fixed season/side scope."""
from sqlalchemy import select

from app.extensions import db
from app.models import Game, Pitch, Player, HitterSeason
from app.services.phase3_analysis import bucket_key, _selected
from app.services.swing_mechanics import create_mechanics
from app.services.savant_bat_tracking import published_tracking, full_scope
from app.services.savant_advanced_swing import published_advanced

FIELDS=('description','pitch_type','release_speed','pitcher_throws','batter_side',
        'balls','strikes','zone','inning_half','bat_speed','swing_length','launch_speed','is_bbe',
        'attack_angle','swing_path_tilt','attack_direction',
        'intercept_ball_minus_batter_pos_x_inches',
        'intercept_ball_minus_batter_pos_y_inches',
        'at_bat_number','pitch_number')


def get_phase5_mechanics(mlbam_id,season,filters):
    player=db.session.get(Player,mlbam_id)
    if player is None or db.session.get(HitterSeason,(mlbam_id,season)) is None:
        return None
    q=(select(*[getattr(Pitch,k) for k in FIELDS],Game.game_date,Game.home_team,Game.away_team)
       .join(Game,Game.game_pk==Pitch.game_pk)
       .where(Pitch.batter_id==mlbam_id,Game.season==season)
       .order_by(Game.game_date,Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number))
    rows=[dict(r) for r in db.session.execute(q).mappings()]
    result=create_mechanics(rows,mlbam_id,season,filters)
    result['published_bat_tracking']=published_tracking(mlbam_id,season,is_full_season=full_scope(filters))
    result['published_advanced_swing']=published_advanced(mlbam_id,season,is_full_season=full_scope(filters))
    result['player']={'mlbam_id':mlbam_id,'name':player.player_name or f'MLB {mlbam_id}'}
    return result
