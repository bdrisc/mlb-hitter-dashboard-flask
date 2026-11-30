"""Measurement denominator, pitch grouping, and filter parity regression fixtures."""
from datetime import date
from app.services.phase3_analysis import validate_filters
from app.services.phase4_visuals import create_visuals


def base(desc, **kw):
    x={'description':desc,'pitch_type':'FF','events':None,'is_bbe':False,'zone':5,
       'batter_side':'R','pitcher_throws':'R','inning_half':'Top','home_team':'BOS',
       'away_team':'NYY','game_date':date(2025,4,1),'balls':0,'strikes':0,
       'plate_x':0.2,'plate_z':2.8,'hc_x':None,'hc_y':None,
       'launch_speed':None,'launch_angle':None,'launch_speed_angle':None}
    x.update(kw);return x

def ledger():
    return [
      base('ball'),
      base('swinging_strike',zone=12,plate_x=1.7,plate_z=3.2,balls=1),
      base('hit_into_play',events='single',is_bbe=True,pitch_type='SL',balls=2,
           hc_x=110,hc_y=87,launch_speed=102,launch_angle=22,launch_speed_angle=6),
      base('hit_into_play',events='field_out',is_bbe=True,pitch_type='CH',balls=0,
           hc_x=125,hc_y=111,launch_speed=84,launch_angle=-12,launch_speed_angle=2,
           batter_side='L',pitcher_throws='L',game_date=date(2025,5,7)),
      base('hit_into_play',events='field_out',is_bbe=True,pitch_type='FC',balls=0,
           hc_x=999,hc_y=100,launch_speed=None,launch_angle=11,plate_x=35,plate_z=-55),
      base('ball',pitch_type='UN',events='intent_walk',balls=3,strikes=1),
    ]

def test_counts_measurement_denominators_and_missing():
    d=create_visuals(ledger(),2025,validate_filters(season=2025))
    assert d['sample']['pitch_rows']==6
    assert d['sample']['bbe']==3
    assert d['sample']['spray_valid']==2
    assert d['sample']['ev_la_valid']==2
    assert d['sample']['tracked_location_valid']==4
    assert d['sample']['dropped_spray']==1
    assert d['sample']['dropped_ev_la']==1
    assert sum(b['pitches'] for b in d['by_count'])==6
    assert sum(sum(row) for row in d['location']['pitches'])==4
    assert sum(t['bbe'] for t in d['trends'])==3
    assert d['trends'][0]['hard_hit_pct']==.5
    assert d['trends'][1]['hard_hit_pct']==0
    assert d['handedness'][0]['pa_ended']==3  # RHB vs RHP includes 2 BBE PA plus IBB
    assert d['handedness'][-1]['pa_ended']==1  # LHB vs LHP


def test_pitch_family_focus_filters_measurements_and_rows():
    d=create_visuals(ledger(),2025,validate_filters(season=2025,group_by='families',bucket='Breaking Balls'))
    assert d['sample']['pitch_rows']==1
    assert d['sample']['bbe']==1
    assert d['spray']['points'][0]['x']==110
    assert d['sample']['ev_la_valid']==1
    empty=create_visuals(ledger(),2025,validate_filters(season=2025,pitcher_hand='L',count='1-2'))
    assert empty['sample']['pitch_rows']==0
    assert all(c['swing_pct'] is None for c in empty['by_count'])


def test_count_filters_choose_pre_pitch_state():
    d=create_visuals(ledger(),2025,validate_filters(season=2025,count='2-0'))
    assert d['sample']['pitch_rows']==1
    assert d['sample']['bbe']==1
    assert d['by_count'][6]['count']=='2-0'
    assert d['by_count'][6]['pitches']==1


def test_hand_and_date_and_team_filters():
    d=create_visuals(ledger(),2025,validate_filters(season=2025,pitcher_hand='L',batter_side='L'))
    assert d['sample']['pitch_rows']==1
    assert d['sample']['ev_la_valid']==1
    dt=create_visuals(ledger(),2025,validate_filters(season=2025,date_from='2025-05-01'))
    assert dt['sample']['pitch_rows']==1
    opponent=create_visuals(ledger(),2025,validate_filters(season=2025,team='NYY',opponent='BOS'))
    assert opponent['sample']['pitch_rows']==6
    home=create_visuals(ledger(),2025,validate_filters(season=2025,home_away='home'))
    assert home['sample']['pitch_rows']==0
