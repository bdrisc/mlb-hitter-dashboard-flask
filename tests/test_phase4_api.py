"""Phase 4 Flask API and frozen source asset-route smoke tests."""
from pathlib import Path
from datetime import date
from app.extensions import db
from app.models import Game, HitterSeason, Player, Pitch

def seed(app):
    with app.app_context():
        db.session.add_all([
            Player(mlb_id=1,player_name='Example Hitter',bats='R',throws='R'),
            Player(mlb_id=2,player_name='Example Pitcher',bats='R',throws='R'),
            Game(game_pk=15,game_date=date(2025,4,1),season=2025,game_type='R',away_team='NYY',home_team='BOS'),
            HitterSeason(mlb_id=1,season=2025,source='test'),
        ])
        db.session.add_all([
            Pitch(pitch_id='15_1_1',game_pk=15,at_bat_number=1,pitch_number=1,
                  pitcher_id=2,batter_id=1,balls=0,strikes=0,pitch_type='FF',pitch_family='Fastballs',
                  batter_side='R',pitcher_throws='R',inning_half='Top',description='ball',zone=5,release_speed=96.4),
            Pitch(pitch_id='15_1_2',game_pk=15,at_bat_number=1,pitch_number=2,
                  pitcher_id=2,batter_id=1,balls=1,strikes=0,pitch_type='SL',pitch_family='Breaking Balls',
                  batter_side='R',pitcher_throws='R',inning_half='Top',description='hit_into_play',events='single',
                  is_bbe=True,launch_speed=98,launch_angle=12,launch_speed_angle=6,zone=5,release_speed=86.1),
        ])
        db.session.commit()


def test_chart_api_and_phase3_filters(app,client):
    seed(app)
    url='/api/v1/hitters/1/visuals?season=2025'
    resp=client.get(url)
    assert resp.status_code==200,resp.get_json()
    value=resp.get_json()
    assert value['sample']['pitch_rows']==2
    assert value['sample']['bbe']==1
    assert value['sample']['ev_la_valid']==1
    assert value['sample']['spray_valid']==0
    assert sum(x['pitches'] for x in value['by_count'])==2
    assert resp.json['location']['tracked_in_display']==0
    b=client.get(url+'&group_by=types&bucket=SL')
    assert b.status_code==200 and b.json['sample']['pitch_rows']==1
    # Measured pitches are assigned to their real velocity bands, not
    # misclassified as 'Unmeasured' because release_speed wasn't queried.
    high=client.get(url+'&group_by=velocity&bucket=95_99')
    assert high.status_code==200 and high.json['sample']['pitch_rows']==1
    middle=client.get(url+'&group_by=velocity&bucket=85_89')
    assert middle.status_code==200 and middle.json['sample']['pitch_rows']==1
    absent=client.get(url+'&group_by=velocity&bucket=missing')
    assert absent.status_code==400
    invalid=client.get(url+'&group_by=velocity&bucket=NOT_A_BAND')
    assert invalid.status_code==400
    assert client.get(url+'&count=5-1').status_code==400
    assert client.get('/api/v1/hitters/1/visuals').status_code==400
    assert client.get('/api/v1/hitters/999/visuals?season=2025').status_code==404


def test_frozen_explorer_route_untouched_when_not_staged(app,client,tmp_path,monkeypatch):
    # Isolate file lookup from any assets installed in the user's project.
    monkeypatch.setattr(app,'root_path',str(tmp_path))
    assert client.get('/contact-explorer/').status_code==503
    data=tmp_path/'contact_explorer';data.mkdir()
    (data/'index.html').write_text('<html><body>FROZEN UPSTREAM</body></html>',encoding='utf8')
    (data/'assets').mkdir();(data/'data').mkdir()
    (data/'assets'/'explorer.js').write_text('/* upstream unchanged */',encoding='utf8')
    (data/'data'/'summary.json').write_text('{"version":1}',encoding='utf8')
    r=client.get('/contact-explorer/?mlbam_id=592450&year=2026')
    assert r.status_code==200
    assert 'FROZEN UPSTREAM' in r.text
    assert 'contact_explorer_bridge.js' in r.text
    assert client.get('/contact-explorer/assets/explorer.js').status_code==200
    assert client.get('/contact-explorer/data/summary.json').json=={'version':1}


def test_unmeasured_velocity_bucket_is_valid_when_pitch_lacks_speed(app,client):
    seed(app)
    with app.app_context():
        pitch=db.session.get(Pitch,'15_1_2')
        pitch.release_speed=None
        db.session.commit()
    url='/api/v1/hitters/1/visuals?season=2025&group_by=velocity'
    unmeasured=client.get(url+'&bucket=missing')
    assert unmeasured.status_code==200,unmeasured.get_json()
    assert unmeasured.json['sample']['pitch_rows']==1
    assert unmeasured.json['sample']['bbe']==1
    measured=client.get(url+'&bucket=95_99')
    assert measured.status_code==200,measured.get_json()
    assert measured.json['sample']['pitch_rows']==1
    assert measured.json['sample']['bbe']==0
