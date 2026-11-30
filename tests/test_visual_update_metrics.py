"""Regression fixtures for post-release competitive-swing and location updates."""
import pytest
from app.services.competitive_swings import annotate_competitive, competitive_swings
from app.services.hitter_stats import compute
from app.services.phase3_analysis import build_analysis, validate_filters
from app.services.phase4_visuals import create_visuals
from app.services.swing_mechanics import tracked_profile


def row(**kw):
    return dict({'description':'foul','pitch_type':'FF','batter_side':'R','pitcher_throws':'R',
                 'balls':0,'strikes':0,'bat_speed':80.,'swing_length':7.,'plate_x':0.,
                 'plate_z':2.5,'sz_top':3.5,'sz_bot':1.5},**kw)


def test_competitive_hard_contact_exception_and_fast_rate():
    rows=[row(bat_speed=60.,description='hit_into_play',launch_speed=90.,swing_length=5.)]+[row(bat_speed=70.+i) for i in range(9)]
    raw,qualified=competitive_swings(rows)
    assert len(raw)==len(qualified)==10
    stats=compute(rows,season=2026)['bat_tracking']
    assert stats['avg_bat_speed']['value']==pytest.approx(72.6)
    assert stats['fast_swing_pct']['value']==.4
    assert stats['fast_swing_pct']['denominator']==10
    assert stats['avg_swing_length']['value']==6.8
    tracking=tracked_profile(rows,2026)['overall']
    assert tracking['competitive_swings']==10
    assert tracking['metrics']['bat_speed']['value']==pytest.approx(stats['avg_bat_speed']['value'])
    assert tracking['metrics']['swing_len']['value']==stats['avg_swing_length']['value']


def test_filter_does_not_requalify_slowest_swing():
    rows=[row(bat_speed=60.,pitcher_throws='L',description='hit_into_play',launch_speed=89.9)]+[row(bat_speed=70.+i) for i in range(9)]
    flags=annotate_competitive(rows)
    assert len(competitive_swings(flags)[1])==9
    assert not competitive_swings(flags[:1])[1]
    filtered=build_analysis(rows,season=2026,filters=validate_filters(season=2026,pitcher_hand='L'))
    assert filtered['stats']['bat_tracking']['avg_bat_speed']['value'] is None
    assert filtered['stats']['bat_tracking']['fast_swing_pct']['value'] is None
    split=tracked_profile(rows,2026)['vs_pitcher_hand']['L']
    assert split['competitive_swings']==0
    assert split['metrics']['bat_speed']['value'] is None


def test_bunt_missing_and_ties_policy():
    rows=[row(bat_speed=70.) for _ in range(10)]+[row(description='foul_bunt',bat_speed=90.),row(bat_speed=None),row(description='ball',bat_speed=80.)]
    raw,qualified=competitive_swings(rows)
    assert len(raw)==len(qualified)==10


def test_zone_code_classification_and_count_conservation():
    rows=[row(zone=i,plate_x=.8,plate_z=2.5) for i in range(1,10)]
    rows += [row(zone=i,plate_x=0.,plate_z=2.5) for i in range(11,15)]
    rows += [row(zone=None,sz_top=None),row(zone=0,plate_x=None)]
    report=create_visuals(rows,2026,validate_filters(season=2026))
    zone=report['location']['zone_grid']
    assert zone['plane']=='middle' and zone['perspective']=='catcher'
    assert zone['classification']=='statcast_zone_code'
    assert zone['plate_width_ft']==pytest.approx(17/12)
    assert zone['median_height_ft']==2
    assert zone['located_with_zone']==13 and zone['located_missing_zone']==2
    assert [c['pitches'] for c in zone['cells']]==[1]*13
    assert sum(c['swings'] for c in zone['cells'])==13
    assert sum(c['whiffs'] for c in zone['cells'])==0
    assert create_visuals(rows,2025,validate_filters(season=2025))['location']['zone_grid']['plane']=='front'


def test_zone_code_survives_missing_coordinates_and_dimensions():
    rows=[row(zone=1,plate_x=None,sz_top=None,description='swinging_strike'),row(zone=14,plate_z=None,sz_bot=None,description='ball')]
    z=create_visuals(rows,2026,validate_filters(season=2026))['location']['zone_grid']
    assert z['located_with_zone']==2 and z['located_missing_zone']==0
    assert z['median_height_ft'] is None and z['dimension_sample']==0
    assert z['display_height_ft']==2 and z['display_height_fallback']
    assert z['cells'][0]['whiffs']==1 and z['cells'][-1]['pitches']==1


def test_new_audit_checks_cross_module_parity():
    from tools.audit_phase8_local import visual_tracking_errors
    rows=[row(bat_speed=50.,pitcher_throws='L')]+[row(bat_speed=70.+i) for i in range(9)]
    filt=validate_filters(season=2026,pitcher_hand='L')
    stats=build_analysis(rows,season=2026,filters=filt)['stats']
    selected=[r for r in annotate_competitive(rows) if r['pitcher_throws']=='L']
    visual=create_visuals(rows,2026,filt)
    mechanics={'bat_tracking':tracked_profile(selected,2026)}
    assert visual_tracking_errors(stats,visual,mechanics,2026)==[]
    visual['location']['zone_grid']['cells'][0]['pitches']+=1
    assert visual_tracking_errors(stats,visual,mechanics,2026)
