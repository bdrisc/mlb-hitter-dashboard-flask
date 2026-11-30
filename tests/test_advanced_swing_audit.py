import sqlite3
from types import SimpleNamespace
from pathlib import Path
from tools.audit_advanced_swing_mechanics import (COLS,KEYS,parse_source,source_url,independent_competitive,summarize,compare,season_audit)
from app.services.swing_mechanics import _summary


def row(**kw):
    return dict(game_pk=1,at_bat_number=1,pitch_number=1,batter_id=10,pitcher_id=20,description='foul',events=None,is_bbe=0,bat_speed=70,launch_speed=None,swing_length=7,batter_side='R',pitcher_throws='L',attack_angle=10,swing_path_tilt=30,attack_direction=-5,intercept_ball_minus_batter_pos_x_inches=20,intercept_ball_minus_batter_pos_y_inches=25,**{}) | kw


def test_reference_mapping_and_scope():
    raw=b'player_id,year,bat_side_formatted,attack_angle,avg_plane_vertical_angle,attack_direction_pullopp,avg_intercept_y_vs_batter,n_swings\n10,2025,L,10,30,-5,25,100\n'
    data,meta=parse_source(raw,2025,'L')
    assert meta['side_scope_confirmed_by_csv'] and data[10]['tilt']==30
    assert data[10]['contact_x'] is None and data[10]['contact_y']==25
    assert not parse_source(raw,2025,'R')[1]['side_scope_confirmed_by_csv']
    assert 'gameType=Regular' in source_url(2025,'L') and 'batSide=L' in source_url(2025,'L')


def test_candidate_bounds_sign_and_population():
    rows=[row(),row(pitch_number=2,batter_side='L',attack_direction=5,swing_path_tilt=190),row(pitch_number=3,description='ball',bat_speed=None,attack_angle=0),row(pitch_number=4,description='hit_into_play',events='sac_bunt',is_bbe=1,bat_speed=30,launch_speed=20)]
    flags=independent_competitive(rows)
    result=summarize(rows,flags,set());c=result['candidates']
    assert c['installed']['tilt']['n']==3
    assert c['bounded_swings']['tilt']['n']==2
    assert c['nonbunt_swings']['attack_angle']['n']==2
    assert c['all_measured_pitches']['attack_angle']['n']==4
    assert c['bounded_swings/flip_L']['attack_direction']['value']==-5
    assert result['diagnostics']['tilt/outside_bounds_on_swing']==1
    assert result['diagnostics']['attack_angle/on_non_swing']==1
    # Keep the historical candidate intact, but validate the revised runtime.
    assert c['installed']['tilt']['value']==(30+190+30)/3
    actual=_summary([{**r,'_competitive_swing_v1':flag} for r,flag in zip(rows,flags)])['metrics']
    for field in COLS:
        candidate=c['competitive'][field]
        assert actual[field]['measured']==c['bounded_swings'][field]['n']
        assert actual[field]['included']==candidate['n']
        assert actual[field]['population']=='measured_competitive_swings'
        if candidate['value'] is None:
            assert actual[field]['value'] is None
        else:
            assert abs(actual[field]['value']-candidate['value'])<.000051
    assert actual['tilt']['value']==30.0
    assert actual['tilt']['included']==2


def test_missing_and_paired_samples():
    p=summarize([row()], [True], set())
    refs={10:dict(attack_angle=11,tilt=30,attack_direction=-5,contact_x=None,contact_y=25)}
    result=compare({10:p},refs,'all')
    assert result['all']['installed']['attack_angle']['mae']==1
    assert result['all']['installed']['contact_x']['n']==0
    assert result['100_plus_measured']['installed']['attack_angle']['n']==0


def test_readonly_sqlite_integration(tmp_path):
    file=tmp_path/'synthetic.sqlite'; con=sqlite3.connect(file)
    con.executescript('CREATE TABLE players (mlb_id INTEGER,player_name TEXT); INSERT INTO players VALUES (10,"Synthetic"); CREATE TABLE hitter_seasons(mlb_id INTEGER,season INTEGER); INSERT INTO hitter_seasons VALUES(10,2025); INSERT INTO hitter_seasons VALUES(10,2026); CREATE TABLE games(game_pk INTEGER,season INTEGER); INSERT INTO games VALUES(1,2025); INSERT INTO games VALUES(2,2026);')
    data=[row(),row(pitch_number=2,batter_side='L'),row(game_pk=2,pitch_number=1,description='swinging_strike',attack_angle=None)]
    keys=list(data[0]);con.execute('CREATE TABLE pitches('+','.join(keys)+')');con.executemany('INSERT INTO pitches VALUES('+','.join('?' for _ in keys)+')',[tuple(r[k] for k in keys) for r in data]);con.commit();con.close();before=file.read_bytes()
    con=sqlite3.connect(file.as_uri()+'?mode=ro',uri=True);con.row_factory=sqlite3.Row;con.execute('PRAGMA query_only=ON')
    for year,n in [(2025,2),(2026,1)]:
        report=season_audit(con,year,{},set(),_summary,(1,1,n),runtime_population='competitive')
        assert not report['internal_failures'] and report['profiles']==1 and report['diagnostics']['all']['pitches']==n
    con.close();assert before==file.read_bytes()
