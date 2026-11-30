from tools.audit_filtered_consistency import (select_rows,bucket,competitive_keys,discipline,ledger,expected_ratios,stats_errors,mechanics_errors,edge_report)

def row(i=1,**kw):
    return dict(game_pk=1,at_bat_number=1,pitch_number=i,batter_id=7,pitcher_id=8,description='foul',events=None,pitch_type='FF',release_speed=95,zone=5,balls=0,strikes=0,batter_side='R',pitcher_throws='R',inning_half='Top',home_team='BOS',away_team='NYY',game_date='2025-04-01',bat_speed=70,swing_length=7,attack_angle=10,swing_path_tilt=30,attack_direction=-5,intercept_ball_minus_batter_pos_x_inches=35,intercept_ball_minus_batter_pos_y_inches=30,**kw)

def replace(r,**kw):return {**r,**kw}
def test_selection_and_velocity():
    a=row(); b=replace(row(2),pitch_type='UN',release_speed=None,inning_half='Bot',strikes=1)
    assert select_rows([a,b],{'team':'BOS','count':'0-1','group_by':'velocity','bucket':'missing'})==[b]
    assert bucket(a,'velocity')=='95_99' and bucket(b,'families')=='Other/Unknown'
    assert select_rows([a,b],{'date_to':'2025-03-31'})==[]

def test_independent_eligibility_and_flag():
    a=row(); b=replace(row(2),pitch_type='UN',description='swinging_pitchout',is_swing=False,is_whiff=False,is_contact=False)
    assert discipline([a,b])['whiff_pct']==(0,1)
    assert discipline([a,b],True)['whiff_pct']==(1,2)
    e,_=edge_report([b]);assert e['untyped_physical']==e['stored_flag_mismatch']==1

def test_frozen_season_flags():
    rows=[replace(row(i),bat_speed=70+i) for i in range(1,11)]
    flags=competitive_keys(rows)
    assert len(flags)==9 and len(competitive_keys(rows[:1]))==1
    assert tuple(rows[0][k] for k in ('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')) not in flags

def test_actual_pure_services_parity():
    from app.services.hitter_stats import compute
    from app.services.swing_mechanics import _summary
    from app.services.competitive_swings import annotate_competitive
    rows=[row(),replace(row(2),description='hit_into_play',events='single',is_bbe=True,launch_speed=100,launch_angle=20,launch_speed_angle=5,bb_type='line_drive',estimated_ba_using_speedangle=.7,estimated_slg_using_speedangle=.8,estimated_woba_using_speedangle=.75),replace(row(3),description='swinging_strike',events='strikeout'),replace(row(4),description='ball',events='walk',bat_speed=None)]
    annotated=annotate_competitive(rows);flags=competitive_keys(rows)
    for sample in (annotated,annotated[1:3],[]):
        assert not stats_errors(compute(sample,season=2025),sample,2025)
        assert not mechanics_errors(_summary(sample),sample,flags)
    assert abs(expected_ratios(rows,2025)['xwoba'][0]-1.441)<1e-12 and expected_ratios(rows,2025)['xwoba'][1]==3

def test_scoring_no_ab_and_missing_expected():
    a=replace(row(),events='field_error',_official_no_ab=True)
    b=replace(row(2),events='field_out')
    assert ledger([a,b],2025)[0]['ab']==1
    assert expected_ratios([a,b],2025)=={'xba':(0,0),'xslg':(0,0),'xwoba':(0,0)}
