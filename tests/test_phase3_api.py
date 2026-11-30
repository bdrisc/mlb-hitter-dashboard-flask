"""Full Flask/SQLAlchemy integration for the Phase 3 analysis endpoint."""
from datetime import date
from app.extensions import db
from app.models import FanGraphsSeason, Game, Pitch, Player, HitterSeason


def seed(app):
    with app.app_context():
        db.session.add_all([
            Player(mlb_id=1,player_name='Example Hitter',bats='R',throws='R'),
            Player(mlb_id=2,player_name='Example Pitcher',bats='R',throws='R'),
            Game(game_pk=15,game_date=date(2025,4,1),season=2025,game_type='R',
                 away_team='NYY',home_team='BOS'),
            HitterSeason(mlb_id=1,season=2025,source='test'),
        ])
        db.session.add_all([
            Pitch(pitch_id='15_1_1',game_pk=15,at_bat_number=1,pitch_number=1,
                  pitcher_id=2,batter_id=1,balls=0,strikes=0,pitch_type='FF',
                  pitch_family='Fastballs',pitch_name='4-Seam Fastball',pitcher_throws='R',
                  batter_side='R',inning_half='Top',description='ball',release_speed=96),
            Pitch(pitch_id='15_1_2',game_pk=15,at_bat_number=1,pitch_number=2,
                  pitcher_id=2,batter_id=1,balls=1,strikes=0,pitch_type='SL',
                  pitch_family='Breaking Balls',pitch_name='Slider',pitcher_throws='R',
                  batter_side='R',inning_half='Top',description='hit_into_play',events='single',
                  release_speed=86,is_bbe=True,launch_speed=98,launch_angle=12,
                  launch_speed_angle=6,bb_type='line_drive',estimated_ba_using_speedangle=.8,
                  estimated_slg_using_speedangle=1.1,estimated_woba_using_speedangle=1.3,
                  woba_denom=1),
        ])
        db.session.add(FanGraphsSeason(mlb_id=1,season=2025,values_json={'wrc_plus':150,'war':4.5},
            source_url='https://www.fangraphs.com/leaders/major-league',source_as_of=date(2026,11,23),
            file_sha256='0'*64))
        db.session.commit()


def test_modes_and_scope(app,client):
    seed(app)
    base='/api/v1/hitters/1/analysis?season=2025'
    r=client.get(base)
    assert r.status_code==200
    data=r.json
    assert data['selected_pitches']==2
    assert data['group_totals']['pitches']==2
    assert data['published_fangraphs']['status']=='published_full_season'
    assert data['platoon_splits']['R']['counts']['pa']==1
    assert data['available_teams']==['NYY']
    assert data['available_opponents']==['BOS']
    r=client.get(base+'&group_by=types')
    assert {g['key'] for g in r.json['groups']}=={'FF','SL'}
    assert r.json['published_fangraphs']['status']=='published_full_season'
    r=client.get(base+'&group_by=velocity')
    assert {g['key'] for g in r.json['groups']}=={'85_89','95_99'}
    r=client.get(base+'&bucket=Breaking+Balls')
    assert r.status_code==200
    assert r.json['stats']['counts']['pa']==1
    assert r.json['group_totals']['pitches']==2
    assert r.json['published_fangraphs']['status']=='not_applicable_filtered_scope'
    for suffix in ['&pitcher_hand=R','&count=0-0','&date_from=2025-04-01','&team=NYY',
                   '&home_away=away','&opponent=BOS']:
        r=client.get(base+suffix)
        assert r.status_code==200, (suffix,r.json)
        assert r.json['published_fangraphs']['status']=='not_applicable_filtered_scope'
    assert client.get(base+'&group_by=velocity&bucket=missing').status_code==400
    assert client.get(base+'&count=3-3').status_code==400
    assert client.get(base+'&date_from=2024-01-01').status_code==400
    assert client.get('/api/v1/hitters/1/analysis').status_code==400
    assert client.get('/api/v1/hitters/999/analysis?season=2025').status_code==404
