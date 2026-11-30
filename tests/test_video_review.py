from datetime import date
import sqlite3

import pytest
from app.extensions import db
from app.models import Player,Game,Pitch,HitterSeason
from app.services.video_index import SCHEMA,SAVANT
from app.services import video_review

PLAY="12345678-1234-1234-1234-123456789abc"


@pytest.fixture
def seeded(app,tmp_path):
    app.config.update(APP_ENV="development",VIDEO_INDEX_PATH=str(tmp_path/"videos.sqlite3"),
                      VIDEO_INLINE_ENABLED=False)
    db.session.add_all([Player(mlb_id=20),Player(mlb_id=21),Player(mlb_id=10,player_name="Opponent")])
    db.session.flush()
    db.session.add_all([HitterSeason(mlb_id=20,season=2026,source="test"),
        HitterSeason(mlb_id=20,season=2025,source="test"),HitterSeason(mlb_id=21,season=2026,source="test"),
        Game(game_pk=1,season=2026,game_date=date(2026,4,1),home_team="BOS",away_team="NYY")])
    db.session.flush()
    db.session.add_all([Pitch(pitch_id=f"1_1_{i}",game_pk=1,pitcher_id=10,batter_id=20,
        at_bat_number=1,pitch_number=i,balls=0,strikes=i-1,pitch_type="FF",
        pitch_family="fastball",pitcher_throws="R",batter_side="L",inning_half="Bot",
        description=d,zone=z,release_speed=96.0) for i,d,z in
        [(1,"swinging_strike",12),(2,"called_strike",5),(3,"foul",5)]])
    db.session.commit()
    with sqlite3.connect(app.config["VIDEO_INDEX_PATH"]) as conn:
        conn.executescript(SCHEMA)
        conn.executemany("INSERT INTO metadata VALUES (?,?)",[
            ("scope","local"),("version","1"),("dashboard","hitter"),("season","2026")])
        conn.executemany("INSERT INTO links VALUES (?,?,?,?,?)",[
            ("1_1_1",1,10,20,PLAY),("1_1_2",1,999,20,"22345678-1234-1234-1234-123456789abc")])
    return app.test_client()


def test_queue_identity_and_filter(seeded):
    url="/api/v1/hitters/20/videos?season=2026"
    data=seeded.get(url).get_json()
    assert data["matching_pitches"]==3 and data["linked_pitches"]==1
    assert data["pitches"][0]["video_url"]==SAVANT+PLAY
    assert data["pitches"][0]["pitcher_name"]=="Opponent"
    assert seeded.get(url+"&outcome=chase&count=0-0&zones=12&team=BOS").get_json()["linked_pitches"]==1
    assert seeded.get(url+"&pitcher_hand=L").get_json()["matching_pitches"]==0
    assert seeded.get(url+"&count=0-1,0-2").get_json()["matching_pitches"]==2
    assert seeded.get(url+"&page=2").get_json()["pitches"]==[]


def test_scope_and_invalid_filters(seeded):
    assert seeded.get("/api/v1/hitters/20/videos?season=2025").get_json()["status"]=="season_not_supported"
    assert seeded.get("/api/v1/hitters/99/videos?season=2026").status_code==404
    for query in ("page=0","outcome=bogus","zones=99"):
        assert seeded.get("/api/v1/hitters/20/videos?season=2026&"+query).status_code==400


def test_clip_security_and_identity(app,seeded,monkeypatch):
    url="/api/v1/hitters/20/videos/1_1_1/clip"
    monkeypatch.setattr(video_review,"resolve_clip",lambda play:"https://sporty-clips.mlb.com/test.mp4")
    assert seeded.get(url).status_code==404
    app.config["VIDEO_INLINE_ENABLED"]=True
    assert seeded.get(url,headers={"X-Video-Review":"1"}).get_json()["clip_url"].endswith("test.mp4")
    assert seeded.get(url,headers={"X-Video-Review":"1","X-Forwarded-For":"127.0.0.1"}).status_code==404
    assert seeded.get("/api/v1/hitters/21/videos/1_1_1/clip",headers={"X-Video-Review":"1"}).status_code==404
    app.config["APP_ENV"]="production"
    assert seeded.get(url,headers={"X-Video-Review":"1"}).status_code==404
    assert not seeded.get("/api/v1/hitters/20/videos?season=2026").get_json()["index_ready"]


def test_absent_index(app,seeded,tmp_path):
    app.config["VIDEO_INDEX_PATH"]=str(tmp_path/"missing")
    data=seeded.get("/api/v1/hitters/20/videos?season=2026").get_json()
    assert data["status"]=="index_unavailable" and data["matching_pitches"]==3
    assert data["linked_pitches"]==0
