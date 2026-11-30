"""Independent exact numerator/denominator fixtures, not just smoke tests."""
import pytest
from app.services.hitter_stats import compute,platoon


def p(event=None, desc='ball', **kw):
    return dict(dict(events=event,description=desc,pitch_type='FF',pitcher_throws='R',
                is_bbe=desc=='hit_into_play',zone=1),**kw)


def test_traditional_exact_slash_line_and_woba_weights():
    # 4 AB: 1B, 2B, K, out; plus BB, HBP, SF; 7 PA.
    rows=[p('single','hit_into_play',bb_type='line_drive',launch_speed=100,
            launch_angle=12,launch_speed_angle=5,estimated_ba_using_speedangle=.7,
            estimated_slg_using_speedangle=1.2,estimated_woba_using_speedangle=.8,woba_denom=1),
          p('double','hit_into_play',bb_type='fly_ball',launch_speed=98,
            launch_angle=25,launch_speed_angle=6,estimated_ba_using_speedangle=.6,
            estimated_slg_using_speedangle=1.5,estimated_woba_using_speedangle=1.4,woba_denom=1),
          p('strikeout','swinging_strike',estimated_woba_using_speedangle=0,woba_denom=1),
          p('field_out','hit_into_play',bb_type='ground_ball',launch_speed=81,
            launch_angle=4,launch_speed_angle=2,estimated_ba_using_speedangle=.2,
            estimated_slg_using_speedangle=.25,estimated_woba_using_speedangle=.25,woba_denom=1),
          p('walk','ball',estimated_woba_using_speedangle=.7,woba_denom=1),
          p('hit_by_pitch','hit_by_pitch',estimated_woba_using_speedangle=.73,woba_denom=1),
          p('sac_fly','hit_into_play',bb_type='fly_ball',launch_speed=87,
            launch_angle=31,launch_speed_angle=3,estimated_woba_using_speedangle=.0,woba_denom=1),
         ]
    d=compute(rows,season=2025)
    assert d['counts']['pa']==7 and d['counts']['ab']==4
    assert d['counts']['h']==2 and d['counts']['tb']==3
    assert d['traditional']['avg']['value']==.5
    assert d['traditional']['obp']['value']==round(4/7,6)
    assert d['traditional']['slg']['value']==.75
    assert d['traditional']['ops']['value']==round(4/7+.75,6)
    assert d['traditional']['k_pct']['value']==round(1/7,6)
    assert d['traditional']['woba_fg_weights']['value']==round((.882+1.252+.691+.722)/7,6)
    assert d['expected']['xba']['value']==.375
    assert d['expected']['xslg']['value']==.7375
    assert d['expected']['xwoba']['value']==round(3.88/7,6)
    assert d['contact_quality']['hard_hit_pct']['value']==.5
    assert d['contact_quality']['barrel_pct']['value']==.25
    assert d['batted_ball']['fly_ball_pct']['value']==.5


def test_missing_expected_excludes_contact_and_preserves_actual_stats():
    rows=[p('single','hit_into_play',bb_type='ground_ball',launch_speed=83,launch_angle=0,
           launch_speed_angle=1,estimated_woba_using_speedangle=None,woba_denom=1)]
    d=compute(rows,season=2026)
    assert d['traditional']['avg']['value']==1
    assert all(m['value'] is None and m['denominator']==0 for m in d['expected'].values())
    assert all(m['contact_missing_omitted']==1 and m['contact_actual_fallback']==0 for m in d['expected'].values())


def test_automatic_events_not_pitches_and_no_pa():
    d=compute([p(None,'automatic_ball',pitch_type='UN'), p('truncated_pa','ball')],season=2026)
    assert d['counts']['pa']==0
    assert d['counts']['tracked_eligible_pitches']==1
    assert d['discipline']['swing_pct']['value']==0


def test_chase_contact_and_swing_denominators():
    rows=[p(desc='swinging_strike',zone=11),p(desc='foul',zone=12),p(desc='ball',zone=1),
          p(desc='called_strike',zone=None)]
    d=compute(rows,season=2025)
    assert d['discipline']['chase_pct']['value']==1
    assert d['discipline']['whiff_pct']['value']==.5
    assert d['discipline']['swstr_pct']['value']==.25
    assert d['discipline']['zone_pct']['value']==round(1/3,6)
    assert d['review_flags']['unclassified_zone']==1


def test_platoon_terminal_event_and_switch_hitter_uses_pitcher_not_roster_hand():
    rows=[p('single','hit_into_play',bb_type='line_drive',pitcher_throws='R'),
          p('home_run','hit_into_play',bb_type='fly_ball',pitcher_throws='L')]
    # Note p helper supplies pitcher_throws by default; override cleanly below.
    d=platoon(rows,season=2025)
    assert d['R']['counts']['h']==1 and d['L']['counts']['hr']==1
    assert d['R']['counts']['pa']==1 and d['L']['counts']['pa']==1


def test_bat_speed_top_90_pct_and_fast_swing():
    rows=[p(desc='foul',bat_speed=70+i) for i in range(10)]
    d=compute(rows,season=2026)
    assert d['bat_tracking']['avg_bat_speed']['value']==75
    assert d['bat_tracking']['fast_swing_pct']['value']==pytest.approx(5/9,abs=1e-6)


def test_physical_pitchout_is_eligible_and_swinging_pitchout_is_whiff():
    rows=[p(None,'pitchout',pitch_type='PO',zone=12),
          p(None,'swinging_pitchout',pitch_type='PO',zone=12)]
    d=compute(rows,season=2026)
    assert d['counts']['tracked_eligible_pitches']==2
    assert d['discipline']['whiff_pct']['value']==1
    assert d['discipline']['swing_pct']['value']==.5


def test_intent_walk_is_official_pa_but_not_woba_denominator_or_pitch_rate():
    rows=[p('intent_walk','automatic_ball',pitch_type='UN'),
          p('walk','ball',estimated_woba_using_speedangle=.71,woba_denom=1)]
    d=compute(rows,season=2025)
    assert d['counts']['pa']==2 and d['counts']['bb']==2
    assert d['counts']['ibb']==1
    assert d['traditional']['bb_pct']['value']==1
    assert d['denominators']['woba_denominator']==1
    assert d['traditional']['woba_fg_weights']['value']==.691
    assert d['counts']['tracked_eligible_pitches']==1
