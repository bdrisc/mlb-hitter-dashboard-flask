"""Read-only season-level league reference plus selected hitter pitch source."""
from sqlalchemy import and_, case, func, select
from flask import current_app
from app.extensions import db
from app.models import Game, Pitch, Player, HitterSeason
from app.services.phase7_discipline import ORDINARY, ZONE_HALF_WIDTH, score_rows

HITTER_FIELDS=('game_pk','description','is_swing','balls','strikes','pitcher_throws',
                'pitch_type','release_speed','zone','plate_x','plate_z','sz_top','sz_bot',
                'inning_half','at_bat_number','pitch_number','batter_side')


def valid_zone_sql():
    return and_(
        Pitch.plate_x.is_not(None),Pitch.plate_z.is_not(None),
        Pitch.sz_top.is_not(None),Pitch.sz_bot.is_not(None),
        Pitch.sz_top>Pitch.sz_bot,Pitch.sz_bot>=0,Pitch.sz_bot<=5,
        Pitch.sz_top>=1,Pitch.sz_top<=7)


def decision_reference_query(mlbam_id,season):
    in_zone=case((and_(func.abs(Pitch.plate_x)<=ZONE_HALF_WIDTH,
                       Pitch.plate_z>=Pitch.sz_bot,Pitch.plate_z<=Pitch.sz_top),1),else_=0)
    return (select(Pitch.balls,Pitch.strikes,Pitch.pitcher_throws,
                        func.count().label('n'),func.sum(in_zone).label('z'))
          .join(Game,Game.game_pk==Pitch.game_pk)
          .where(Game.season==season,Pitch.batter_id!=mlbam_id,
                 Pitch.description.in_(ORDINARY),Pitch.pitcher_throws.in_(['L','R']),valid_zone_sql())
          .group_by(Pitch.balls,Pitch.strikes,Pitch.pitcher_throws))


def get_phase7_discipline(mlbam_id,season,filters):
    player=db.session.get(Player,mlbam_id)
    if player is None or db.session.get(HitterSeason,(mlbam_id,season)) is None:return None
    cols=[getattr(Pitch,c) for c in HITTER_FIELDS]+[Game.game_date,Game.home_team,Game.away_team]
    q=(select(*cols).join(Game,Game.game_pk==Pitch.game_pk)
       .where(Game.season==season,Pitch.batter_id==mlbam_id)
       .order_by(Game.game_date,Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number))
    rows=[dict(r) for r in db.session.execute(q).mappings()]
    public = current_app.extensions.get("public_hitter_snapshot")
    if public is not None:
        if season != 2026 or mlbam_id not in public['decision_reference']:
            raise ValueError('Missing public full-league decision reference')
        reference = public['decision_reference'][mlbam_id]
    else:
        reference = {(int(r.balls),int(r.strikes),r.pitcher_throws):(int(r.n),int(r.z or 0))
                     for r in db.session.execute(decision_reference_query(mlbam_id,season))}
    out=score_rows(rows,reference,season=season,mlbam_id=mlbam_id,filters=filters)
    out['player']={'mlbam_id':int(mlbam_id),'name':player.player_name or f'MLB {mlbam_id}'}
    return out
