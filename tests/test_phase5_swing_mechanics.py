"""Phase 5 model contract, denominators, filtered scope and Flask API."""
from datetime import date
import math
import pytest
from app.extensions import db
from app.models import Game, HitterSeason, Pitch, Player
from app.services.phase3_analysis import validate_filters
from app.services.swing_mechanics import (
    get_bundle, model_profiles, model_scope_allowed, create_mechanics,
    measured, simulate, predict_full_fit, profile_lookup,
)


def _filters(**kw):return validate_filters(season=2026,**kw)


def test_frozen_bundle_contract():
    b=get_bundle()
    assert b['counts']['seasons']=={'2024':512,'2025':514,'2026':522}
    assert b['counts']['profiles']==1548
    assert len(profile_lookup())==482+482+490
    assert b['models']['contact_rate']['validation']['oof_rmse']==pytest.approx(.048976384,abs=1e-7)
    assert b['models']['xwobacon']['validation']['oof_rmse']==pytest.approx(.036854497,abs=1e-7)
    for p in b['profiles'][::47]:
        for target in ('contact_rate','xwobacon'):
            m=b['models'][target]
            score=p['scores'][target]
            fit=predict_full_fit(m,p['features'],b['features'],target)
            assert fit==pytest.approx(score['fitted_prediction'],abs=1e-10)
            assert m['intercept']+sum(score['fitted_contributions'].values())==pytest.approx(score['fitted_prediction'],abs=1e-10)


def test_measured_denominators_and_filtered_model_scope():
    data=[
        {'game_date':date(2026,4,1),'description':'swinging_strike','pitch_type':'FF','release_speed':96,
         'batter_side':'R','pitcher_throws':'R','balls':0,'strikes':0,'bat_speed':74.0,'swing_length':7.2},
        {'game_date':date(2026,4,1),'description':'foul','pitch_type':'SL','release_speed':86,
         'batter_side':'R','pitcher_throws':'R','balls':0,'strikes':1,'bat_speed':None,'swing_length':None},
        {'game_date':date(2026,4,1),'description':'ball','pitch_type':'FF','release_speed':95,
         'batter_side':'R','pitcher_throws':'R','balls':1,'strikes':1,'bat_speed':83.0},
        {'game_date':date(2026,5,1),'description':'hit_into_play','pitch_type':'FF','release_speed':98,
         'batter_side':'R','pitcher_throws':'L','balls':1,'strikes':1,'bat_speed':81.0,'swing_length':7.5},
    ]
    whole=create_mechanics(data,592450,2026,_filters())
    tracked=whole['bat_tracking']['overall']
    assert tracked['swings']==3
    assert tracked['metrics']['bat_speed']['measured']==2
    assert tracked['metrics']['bat_speed']['value']==77.5
    assert tracked['metrics']['bat_speed']['coverage']==pytest.approx(2/3,abs=1e-6)
    assert whole['published_swing_plus']['status']=='season_side_descriptive'
    assert len(whole['published_swing_plus']['profiles'])>=1
    filtered=create_mechanics(data,592450,2026,_filters(count='0-0'))
    assert filtered['bat_tracking']['overall']['swings']==1
    assert filtered['published_swing_plus']['status']=='not_applicable_filtered_scope'
    assert filtered['published_swing_plus']['profiles']==[]
    groups=create_mechanics(data,592450,2026,_filters(group_by='types',bucket='SL'))
    assert groups['bat_tracking']['overall']['swings']==1
    assert groups['published_swing_plus']['status']=='not_applicable_filtered_scope'
    with pytest.raises(ValueError):create_mechanics(data,592450,2026,_filters(group_by='velocity',bucket='missing'))
    assert measured('bat_speed',None) is None
    assert measured('swing_len',0) is None


def test_models_handedness_and_noncausal_scenarios():
    profiles=model_profiles(592450,2026)
    assert len(profiles)>=1
    hand=profiles[0]['side']
    assert model_scope_allowed(_filters(batter_side=hand))
    assert not model_scope_allowed(_filters(pitcher_hand='R'))
    a=simulate(592450,2026,hand,{'bat_speed':1.0})
    assert a['status']=='hypothetical_noncausal'
    assert a['results']['contact_rate']['delta']==pytest.approx(a['results']['contact_rate']['after']-a['results']['contact_rate']['before'],abs=2e-6)
    with pytest.raises(ValueError):simulate(592450,2026,hand,{'side_enc':1.0})
    with pytest.raises(ValueError):simulate(592450,2026,hand,{'bat_speed':999})
    with pytest.raises(ValueError):simulate(592450,2026,'S',{'bat_speed':1.0})


def _seed(app):
    with app.app_context():
        db.session.add_all([
            Player(mlb_id=592450,player_name='Aaron Judge',bats='R',throws='R'),
            Player(mlb_id=2,player_name='Test Pitcher',bats='R',throws='R'),
            Game(game_pk=157,game_date=date(2026,4,13),season=2026,game_type='R',home_team='NYY',away_team='BOS'),
            HitterSeason(mlb_id=592450,season=2026,source='fixture'),
        ])
        db.session.add_all([
            Pitch(pitch_id='p1',game_pk=157,at_bat_number=1,pitch_number=1,pitcher_id=2,batter_id=592450,
                  balls=0,strikes=0,pitch_type='FF',pitch_family='Fastballs',release_speed=95,description='foul',
                  batter_side='R',pitcher_throws='R',inning_half='Bot',bat_speed=77.0,swing_length=7.3,attack_angle=12.0),
            Pitch(pitch_id='p2',game_pk=157,at_bat_number=1,pitch_number=2,pitcher_id=2,batter_id=592450,
                  balls=0,strikes=1,pitch_type='SL',pitch_family='Breaking Balls',release_speed=85,description='swinging_strike',
                  batter_side='R',pitcher_throws='R',inning_half='Bot',bat_speed=None,swing_length=None),
        ])
        db.session.commit()


def test_phase5_api_scope_and_sensitivity(app,client):
    _seed(app)
    url='/api/v1/hitters/592450/swing-mechanics?season=2026'
    r=client.get(url)
    assert r.status_code==200,r.get_json()
    data=r.json
    assert data['bat_tracking']['overall']['pitches']==2
    assert data['bat_tracking']['overall']['swings']==2
    assert data['bat_tracking']['overall']['metrics']['bat_speed']['measured']==1
    assert data['published_swing_plus']['status']=='season_side_descriptive'
    assert data['published_swing_plus']['profiles']
    for suffix in ['&count=0-0','&group_by=types&bucket=FF','&pitcher_hand=R','&date_from=2026-04-01']:
        res=client.get(url+suffix)
        assert res.status_code==200,res.get_json()
        assert res.json['published_swing_plus']['status']=='not_applicable_filtered_scope'
    side=client.get(url+'&batter_side=R')
    assert side.json['published_swing_plus']['status']=='season_side_descriptive'
    assert len(side.json['published_swing_plus']['profiles'])==1
    assert client.get(url+'&group_by=velocity&bucket=missing').status_code==400
    assert client.get('/api/v1/hitters/592450/swing-mechanics?season=2023').status_code==400
    assert client.get('/api/v1/hitters/999/swing-mechanics?season=2026').status_code==404
    scenario=client.post('/api/v1/hitters/592450/swing-sensitivity',json={'season':2026,'side':'R','changes':{'bat_speed':1}})
    assert scenario.status_code==200,scenario.get_json()
    assert scenario.json['status']=='hypothetical_noncausal'
    invalid=client.post('/api/v1/hitters/592450/swing-sensitivity',json={'season':2026,'side':'R','changes':{'side_enc':1}})
    assert invalid.status_code==400
    html=client.get('/hitter-dashboard').data
    assert b'id="overview-section"' in html
    assert b'id="bat-stats"' in html
    assert b'id="swing-mechanics-section"' not in html
    assert b'id="swing-run-scenario"' not in html
    script=client.get('/static/hitter_phase5.js').data
    assert b'cSwing+' in script and b'dSwing+' in script
    assert b'published_swing_plus' in script and b'oof_plus' in script
