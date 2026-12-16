"""App integration when Flask dependencies installed in the project virtualenv."""
from app.extensions import db
from app.models import Game, Player, HitterSeason, Pitch


def test_stats_route_empty_registered_hitter(app,client):
    with app.app_context():
        db.session.add(Player(mlb_id=592450,player_name='Aaron Judge',bats='R',throws='R'))
        db.session.add(HitterSeason(mlb_id=592450,season=2025,source='test'))
        db.session.commit()
    result=client.get('/api/v1/hitters/592450/stats?season=2025')
    assert result.status_code==200
    assert result.json['counts']['pitches']==0
    assert result.json['published_fangraphs']['status']=='not_imported'
    assert client.get('/api/v1/hitters/592450/stats').status_code==400
    assert client.get('/api/v1/hitters/592450/stats?season=2025&pitcher_hand=S').status_code==400


def test_stats_route_one_event_with_platoon(app,client):
    from datetime import date
    with app.app_context():
        db.session.add_all([Player(mlb_id=1,player_name='Batter'),Player(mlb_id=2,player_name='Pitcher'),
            Game(game_pk=12345,game_date=date(2025,4,1),season=2025,game_type='R'),
            HitterSeason(mlb_id=1,season=2025,source='test')])
        db.session.add(Pitch(pitch_id='12345_1_1',game_pk=12345,at_bat_number=1,pitch_number=1,
          pitcher_id=2,batter_id=1,balls=0,strikes=0,pitch_type='FF',pitch_family='Fastballs',
          pitcher_throws='R',description='hit_into_play',events='home_run',is_swing=True,
          is_whiff=False,is_contact=True,is_bbe=True,launch_speed=110,launch_angle=27,
          launch_speed_angle=6,bb_type='fly_ball',estimated_ba_using_speedangle=.9,
          estimated_slg_using_speedangle=3.5,estimated_woba_using_speedangle=1.9,woba_denom=1))
        db.session.commit()
    r=client.get('/api/v1/hitters/1/stats?season=2025')
    assert r.status_code==200
    assert r.json['counts']['hr']==1
    assert r.json['contact_quality']['barrel_pct']['value']==1
    assert r.json['platoon_splits']['R']['counts']['pa']==1
    assert r.json['platoon_splits']['L']['counts']['pa']==0
    split=client.get('/api/v1/hitters/1/stats?season=2025&pitcher_hand=R').json
    assert split['published_fangraphs']['status']=='not_applicable_filtered_scope'


def test_published_expected_scope(app,client,monkeypatch):
    from datetime import date
    from app.services import savant_expected
    snap={'seasons':{'2025':{'source_url':'source','sha256':'hash','players':{'1':{'pa':1,'xba':.4,'xslg':.5,'xwoba':.6}}}}}
    monkeypatch.setattr(savant_expected,'load_snapshot',lambda:snap)
    with app.app_context():
        db.session.add_all([Player(mlb_id=1,player_name='Batter'),Player(mlb_id=2,player_name='Pitcher'),Game(game_pk=12345,game_date=date(2025,4,1),season=2025,game_type='R'),HitterSeason(mlb_id=1,season=2025,source='test')])
        db.session.add(Pitch(pitch_id='12345_1_1',game_pk=12345,at_bat_number=1,pitch_number=1,pitcher_id=2,batter_id=1,balls=0,strikes=0,pitch_type='FF',pitch_family='Fastballs',pitcher_throws='R',description='hit_into_play',events='single',is_swing=True,is_whiff=False,is_contact=True,is_bbe=True,estimated_ba_using_speedangle=.2,estimated_slg_using_speedangle=.3,estimated_woba_using_speedangle=.25,woba_denom=1))
        db.session.commit()
    prefix='/api/v1/hitters/1/'
    assert client.get(prefix+'stats?season=2025').json['expected']['xba']['value']==.4
    assert client.get(prefix+'stats?season=2025&pitcher_hand=R').json['expected']['xba']['value']==.2
    a=client.get(prefix+'analysis?season=2025').json
    assert a['stats']['expected']['xba']['value']==.4
    assert a['groups'][0]['expected']['xba']['value']==.2
    assert client.get(prefix+'analysis?season=2025&count=0-0').json['stats']['expected']['xba']['value']==.2

def test_evaluation_overview_reuses_stats_and_preserves_season_scope(app, client, monkeypatch):
    from datetime import date
    from app.services import evaluation_overview

    monkeypatch.setattr(evaluation_overview, "model_profiles", lambda *args: [])
    with app.app_context():
        db.session.add_all([
            Player(mlb_id=1, player_name="Batter"),
            Player(mlb_id=2, player_name="Pitcher"),
            Game(game_pk=12345, game_date=date(2025, 4, 1), season=2025, game_type="R"),
            HitterSeason(mlb_id=1, season=2025, source="test"),
        ])
        db.session.add(Pitch(
            pitch_id="12345_1_1", game_pk=12345, at_bat_number=1, pitch_number=1,
            pitcher_id=2, batter_id=1, balls=0, strikes=0, pitch_type="FF",
            pitch_family="Fastballs", pitcher_throws="R", description="hit_into_play",
            events="single", is_swing=True, is_whiff=False, is_contact=True,
            is_bbe=True, estimated_woba_using_speedangle=.25, woba_denom=1,
        ))
        db.session.commit()
    prefix = "/api/v1/hitters/1/"
    stats = client.get(prefix + "stats?season=2025").json
    response = client.get(prefix + "evaluation-overview?season=2025")
    assert response.status_code == 200
    assert response.json["scope"] == "full_season"
    assert response.json["player_id"] == 1
    assert response.json["season"] == 2025
    cards = {r["key"]: r for r in response.json["metrics"]}
    assert len(cards) == 8
    assert cards["woba_fg_weights"]["value"] == stats["traditional"]["woba_fg_weights"]["value"]
    assert cards["wrc_plus"]["value"] is None
    assert all("previous" not in r for r in cards.values())
    assert client.get(prefix + "evaluation-overview?season=2024").status_code == 400
    assert client.get("/api/v1/hitters/999999/evaluation-overview?season=2025").status_code == 404
