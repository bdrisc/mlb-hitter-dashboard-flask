"""Test the presentation reference without modifying certified statistics."""
import pytest
from sqlalchemy import Table, Column, Integer, String, MetaData, create_engine
from app.services.league_zone_reference import reference_query, comparison
from app.services.phase4_visuals import create_visuals
from app.services.phase3_analysis import validate_filters


def test_sql_reference_matches_eligibility_and_separates_seasons_sides_zones():
    meta=MetaData()
    game=Table('game',meta,Column('game_pk',Integer,primary_key=True),Column('season',Integer),Column('game_type',String))
    pitch=Table('pitch',meta,Column('game_pk',Integer),Column('batter_side',String),Column('zone',Integer),Column('pitch_type',String),Column('description',String))
    engine=create_engine('sqlite://');meta.create_all(engine)
    def p(desc,side='R',zone=5,typ='FF',g=1):
        return dict(game_pk=g,batter_side=side,zone=zone,pitch_type=typ,description=desc)
    with engine.begin() as c:
        c.execute(game.insert(),[dict(game_pk=i,season=year,game_type=typ) for i,year,typ in [(1,2025,'R'),(2,2026,'R'),(3,2025,'P')]])
        c.execute(pitch.insert(),[p('ball'),p('foul'),p('swinging_strike'),p('foul_tip'),p('swinging_pitchout',typ='PO'),p('ball','L'),p('foul','L',11),p('foul',typ='UN'),p('foul',typ='IN'),p('foul',zone=0),p('foul',side=None),p('automatic_ball'),p('foul',g=2),p('foul',g=3)])
        rows=c.execute(reference_query(pitch,game,2025)).all()
    assert {(r.batter_side,r.zone):(r.pitches,r.swings,r.whiffs) for r in rows}=={('R',5):(5,4,3),('L',5):(1,0,0),('L',11):(1,1,0)}
    engine.dispose()


def test_switch_hitter_weights_each_metric_by_its_own_denominator():
    c={'zone':5,'pitches':10,'swings':5,'whiffs':2}
    sides={'L':{'pitches':6,'swings':2},'R':{'pitches':4,'swings':3}}
    ref={('L',5):{'pitches':100,'swings':20,'whiffs':10},('R',5):{'pitches':100,'swings':80,'whiffs':8}}
    result=comparison(c,sides,ref)
    assert result['swing_pct']['league_rate']==pytest.approx(.44)
    assert result['swing_pct']['delta']==pytest.approx(.06)
    assert result['whiff_pct']['league_rate']==pytest.approx(.26)
    assert result['whiff_pct']['delta']==pytest.approx(.14)


def test_missing_side_reference_or_denominator_is_neutral():
    ref={('R',5):{'pitches':10,'swings':2,'whiffs':1}}
    c={'zone':5,'pitches':2,'swings':0,'whiffs':0}
    out=comparison(c,{'R':{'pitches':1,'swings':0}},ref)
    assert out['swing_pct']['league_rate'] is None
    assert out['whiff_pct']['delta'] is None
    assert out['swing_pct']['matched_denominator']==1


def test_visual_reference_uses_filtered_side_mix_without_changing_counts():
    def p(desc,side):
        return dict(description=desc,batter_side=side,pitch_type='FF',zone=5,pitcher_throws='R',balls=0,strikes=0)
    rows=[p('ball','L'),p('foul','L'),p('swinging_strike','R')]
    ref={('L',5):{'pitches':100,'swings':40,'whiffs':4},('R',5):{'pitches':100,'swings':80,'whiffs':40}}
    filt=validate_filters(season=2026,batter_side='L')
    original=create_visuals(rows,2026,filt)
    actual=create_visuals(rows,2026,filt,league_reference=ref)
    cell=actual['location']['zone_grid']['cells'][4]
    cmp=cell['league_comparison']
    assert cmp['swing_pct']['league_rate']==.4
    assert cmp['whiff_pct']['league_rate']==.1
    for c in actual['location']['zone_grid']['cells']:c.pop('league_comparison')
    assert original==actual
