"""Phase 3: terminal-PA attribution and group denominator contract."""
from datetime import date
import pytest

from app.services.phase3_analysis import (
    build_analysis, bucket_key, validate_filters, velocity_band,
)


def item(pt, desc, *, event=None, mph=None, side='R', throws='R', balls=0, strikes=0, home='BOS',
         away='NYY',half='Top',game_date=date(2025, 4, 1),**extra):
    return {'pitch_type':pt,'description':desc,'events':event,'release_speed':mph,
            'pitcher_throws':throws,'batter_side':side,'balls':balls,'strikes':strikes,
            'home_team':home,'away_team':away,'inning_half':half,'game_date':game_date,
            'zone':5,'bb_type':None,'launch_speed':None,'launch_angle':None,
            'launch_speed_angle':None,'is_bbe':False,**extra}


@pytest.fixture
def ledger():
    return [
        item('FF','ball',mph=96),
        item('SL','hit_into_play',event='single',mph=85,throws='L',balls=1,
             bb_type='line_drive',is_bbe=True,launch_speed=100,launch_angle=15,
             launch_speed_angle=6,estimated_ba_using_speedangle=.9,
             estimated_slg_using_speedangle=1.3,estimated_woba_using_speedangle=1.0,woba_denom=1),
        item('FF','swinging_strike',event='strikeout',mph=100.0,strikes=2,
             estimated_woba_using_speedangle=0,woba_denom=1),
        item('UN','ball',event='intent_walk',mph=None,balls=3),
        item('FC','hit_into_play',event='home_run',mph=89.999,
             bb_type='fly_ball',is_bbe=True,launch_speed=106,launch_angle=27,
             launch_speed_angle=6,estimated_ba_using_speedangle=.85,
             estimated_slg_using_speedangle=3.7,estimated_woba_using_speedangle=1.8,woba_denom=1),
    ]


def test_family_partition_terminal_attribution(ledger):
    result=build_analysis(ledger,season=2025,filters=validate_filters(season=2025))
    groups={group['key']:group for group in result['groups']}
    assert result['base_pitches']==result['selected_pitches']==5
    assert result['group_totals']=={'pitches':5,'tracked_pitches':4,'pa_ended':4}
    assert {name:g['pitches'] for name,g in groups.items()}=={
        'Fastballs':3,'Breaking Balls':1,'Other/Unknown':1}
    assert {name:g['pa_ended'] for name,g in groups.items()}=={
        'Fastballs':2,'Breaking Balls':1,'Other/Unknown':1}
    assert result['stats']['counts']['pa']==4
    assert groups['Breaking Balls']['traditional']['avg']['value']==1.0
    assert groups['Fastballs']['traditional']['avg']['value']==.5
    assert groups['Fastballs']['discipline']['swing_pct']['denominator']==3
    assert groups['Other/Unknown']['discipline']['swing_pct']['denominator']==0
    assert round(sum(g['share_pct'] for g in result['groups']),3)==100.0
    assert result['available_teams']==['NYY']
    assert result['available_opponents']==['BOS']
    assert result['is_full_season'] is True


def test_bucket_drilldown_does_not_shrink_comparison(ledger):
    filters=validate_filters(season=2025,group_by='families',bucket='Breaking Balls')
    result=build_analysis(ledger,season=2025,filters=filters)
    assert result['base_pitches']==5
    assert result['selected_pitches']==1
    assert result['stats']['counts']['pa']==1
    assert result['stats']['traditional']['avg']['value']==1.0
    assert result['group_totals']['pitches']==5
    assert result['is_full_season'] is False


def test_types_partition_and_type_names(ledger):
    result=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,group_by='types'))
    assert {row['key'] for row in result['groups']}=={'FF','FC','SL','UN'}
    assert sum(row['pitches'] for row in result['groups'])==5
    assert next(g for g in result['groups'] if g['key']=='SL')['pa_ended']==1


def test_velocity_boundaries_and_missing(ledger):
    assert velocity_band({'release_speed':79.999})=='lt80'
    assert velocity_band({'release_speed':80})=='80_84'
    assert velocity_band({'release_speed':84.999})=='80_84'
    assert velocity_band({'release_speed':85})=='85_89'
    assert velocity_band({'release_speed':89.999})=='85_89'
    assert velocity_band({'release_speed':90})=='90_94'
    assert velocity_band({'release_speed':95})=='95_99'
    assert velocity_band({'release_speed':100})=='ge100'
    assert velocity_band({'release_speed':None})=='missing'
    assert velocity_band({'release_speed':350})=='missing'
    assert velocity_band({'release_speed':float('nan')})=='missing'
    result=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,group_by='velocity'))
    assert {row['key']:row['pitches'] for row in result['groups']}=={
        '85_89':2,'95_99':1,'ge100':1,'missing':1}
    assert sum(g['pa_ended'] for g in result['groups'])==4
    assert next(g for g in result['groups'] if g['key']=='missing')['pa_ended']==1


def test_pitch_count_not_whole_pa_exposure(ledger):
    analysis=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,count='0-0'))
    assert analysis['selected_pitches']==2
    assert analysis['stats']['counts']['pa']==1   # FF ball has no terminal PA; FC HR does
    assert analysis['stats']['counts']['hr']==1
    assert analysis['is_full_season'] is False


def test_hand_and_team_and_home_away_filters(ledger):
    all_=build_analysis(ledger,season=2025,filters=validate_filters(season=2025))
    assert all_['platoon_splits']['L']['counts']['pa']==1
    assert all_['platoon_splits']['R']['counts']['pa']==3
    left=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,pitcher_hand='L'))
    assert left['stats']['counts']['pa']==1
    assert left['stats']['counts']['pitches']==1
    assert left['is_full_season'] is False
    home=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,home_away='home'))
    assert home['selected_pitches']==0
    away=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,team='NYY',opponent='BOS',home_away='away'))
    assert away['selected_pitches']==5
    wrong=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,team='BOS'))
    assert wrong['selected_pitches']==0


def test_date_and_batting_hand_filters(ledger):
    filt=validate_filters(season=2025,date_from='2025-04-02')
    result=build_analysis(ledger,season=2025,filters=filt)
    assert result['selected_pitches']==0
    assert result['is_full_season'] is False
    side=build_analysis(ledger,season=2025,filters=validate_filters(season=2025,batter_side='L'))
    assert side['selected_pitches']==0


def test_invalid_values_refused(ledger):
    bad=[{'pitcher_hand':'S'},{'batter_side':'S'},{'count':'4-2'},
         {'group_by':'stuff'},{'date_from':'2024-03-01'},
         {'date_from':'2025-06-01','date_to':'2025-05-01'},
         {'date_from':'banana'},{'team':'SELECT *'},{'home_away':'neutral'}]
    for fields in bad:
        with pytest.raises(ValueError):validate_filters(season=2025,**fields)
    with pytest.raises(ValueError):
        build_analysis(ledger,season=2025,filters=validate_filters(season=2025,bucket='NOT_A_PITCH_GROUP'))
