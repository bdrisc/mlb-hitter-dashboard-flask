"""One-batter/one-season read-only query, never materialize an entire MLB season."""
from __future__ import annotations
from sqlalchemy import select
from flask import current_app
from app.extensions import db
from app.models import Game, Pitch, Player, HitterSeason
from app.services.hitter_stats import compute, platoon
from app.services.fangraphs_published import read_season
from app.services.savant_expected import apply_published_expected
from app.services.savant_bat_tracking import published_tracking
from app.services.traditional_scoring import KEYS, correct_rows, apply_full_season_credit

FIELDS=KEYS+('description','events','pitch_type','pitcher_throws','batter_side','is_bbe','zone',
        'bb_type','launch_speed','launch_angle','launch_speed_angle',
        'estimated_ba_using_speedangle','estimated_slg_using_speedangle',
        'estimated_woba_using_speedangle','woba_denom','woba_value','bat_speed','swing_length')

def fetch_scoring_row(entry):
    q=select(*[getattr(Pitch,k) for k in KEYS],Pitch.events).join(Game,Game.game_pk==Pitch.game_pk)
    q=q.where(Game.season==entry['season'],*[getattr(Pitch,k)==entry[k] for k in KEYS])
    row=db.session.execute(q).mappings().one_or_none()
    if row is not None:
        return dict(row)
    public = current_app.extensions.get("public_hitter_snapshot")
    if public is not None and entry["season"] == 2026:
        return public["scoring_rows"].get(tuple(entry[k] for k in KEYS))
    return None


def get_stats(mlbam_id: int, season: int, pitcher_hand: str | None):
    if db.session.get(Player,mlbam_id) is None or db.session.get(HitterSeason,(mlbam_id,season)) is None:
        return None
    cols=[getattr(Pitch,f) for f in FIELDS]
    query=(select(*cols).join(Game,Game.game_pk==Pitch.game_pk)
           .where(Pitch.batter_id==mlbam_id,Game.season==season)
           .order_by(Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number))
    rows=correct_rows([dict(row) for row in db.session.execute(query).mappings()],season)
    full=compute(rows,season=season)
    splits=platoon(rows,season=season)
    selected=full if pitcher_hand is None else splits[pitcher_hand]
    if pitcher_hand is None:
        apply_full_season_credit(selected,rows,season,mlbam_id,fetch_scoring_row)
        apply_published_expected(selected,mlbam_id,season)
    selected['published_bat_tracking']=published_tracking(mlbam_id,season,is_full_season=pitcher_hand is None)
    selected.update({'platoon_splits':{
      hand:{'counts':s['counts'],'traditional':s['traditional'],
            'discipline':s['discipline'],'contact_quality':s['contact_quality'],
            'expected':s['expected']} for hand,s in splits.items()},
      'published_fangraphs':read_season(mlbam_id,season,is_full_season=pitcher_hand is None),
      'player':{'mlbam_id':mlbam_id,'name':db.session.get(Player,mlbam_id).player_name},
      'filter_policy':'pitcher_hand applies to every pitch; terminal PA outcome credited to finishing pitcher. Full-season actual outcome totals use official batting credit on verified two-strike substitutions; filtered splits retain actual terminal batter. FG published season values never inherit splits.'})
    return selected


def analysis_rows(mlbam_id,season):
    """Identical input rows for live analysis and offline league references."""
    extras=('pitch_name','pitch_family','release_speed','balls','strikes','inning_half')
    cols=[getattr(Pitch,field) for field in FIELDS + extras]+[Game.game_date,Game.home_team,Game.away_team]
    q=(select(*cols).join(Game,Game.game_pk==Pitch.game_pk)
        .where(Pitch.batter_id==mlbam_id,Game.season==season)
        .order_by(Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number))
    rows=correct_rows([dict(r) for r in db.session.execute(q).mappings()],season)
    return rows


def get_phase3_analysis(mlbam_id: int, season: int, filters: dict):
    """Read one hitter-season once; no changes to existing Phase 2 endpoints."""
    from app.services.phase3_analysis import build_analysis
    player=db.session.get(Player,mlbam_id)
    if player is None or db.session.get(HitterSeason,(mlbam_id,season)) is None:
        return None
    rows=analysis_rows(mlbam_id,season)
    result=build_analysis(rows,season=season,filters=filters)
    if result['is_full_season']:
        apply_full_season_credit(result['stats'],rows,season,mlbam_id,fetch_scoring_row)
        apply_published_expected(result['stats'],mlbam_id,season)
    result['stats']['published_bat_tracking']=published_tracking(mlbam_id,season,is_full_season=result['is_full_season'])
    result['attribution_note'] += ' Official full-season batting credit may differ from terminal-batter splits on verified two-strike substitutions.'
    result['player']={'mlbam_id':mlbam_id,'name':player.player_name or f'MLB {mlbam_id}',
                      'bats':player.bats,'throws':player.throws}
    result['published_fangraphs']=read_season(mlbam_id,season,is_full_season=result['is_full_season'])
    from app.services.performance_percentiles import attach_percentiles, observed_batting_side
    return attach_percentiles(result, mlbam_id, observed_batting_side(rows, filters))
