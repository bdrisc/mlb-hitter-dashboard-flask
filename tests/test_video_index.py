import csv
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from tools.build_video_index import build_index
from app.services.video_index import SAVANT, official_play_id

PLAY = "12345678-1234-1234-1234-123456789abc"


def fixture(tmp_path):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE games (game_pk INTEGER PRIMARY KEY, season INTEGER)"))
        conn.execute(text("CREATE TABLE pitches (pitch_id TEXT PRIMARY KEY, game_pk INTEGER, pitcher_id INTEGER, batter_id INTEGER)"))
        conn.execute(text("INSERT INTO games VALUES (1,2026),(2,2025)"))
        conn.execute(text("INSERT INTO pitches VALUES ('1_1_1',1,10,20),('1_1_2',1,10,20),('2_1_1',2,10,20),('1_2_1',1,10,21)"))
    path = tmp_path / "video_links_matched.csv"
    return engine, path, tmp_path / "index.sqlite3"


def write(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["pitch_id", "game_pk", "pitcher", "batter", "video_url"])
        writer.writerows(rows)


def test_exact_matches_coverage_and_season(tmp_path):
    engine, path, dest = fixture(tmp_path)
    row = ("1_1_1", 1, 10, 20, SAVANT + PLAY)
    write(path, [row, row, ("2_1_1",2,10,20,SAVANT + PLAY)])
    result = build_index(engine, [path], dest, "local")
    assert (result["linked"], result["outside_scope"], result["duplicates"]) == (1,1,1)
    assert result["dashboard_pitches"] == 3
    assert result["unlinked_pitches"] == 2
    assert result["hitters_with_links"] == 1
    assert result["by_hitter"] == [{"batter_id":20,"pitches":2,"linked":1},{"batter_id":21,"pitches":1,"linked":0}]
    with sqlite3.connect(dest) as conn:
        assert dict(conn.execute("SELECT key,value FROM metadata"))["dashboard"] == "hitter"
        assert conn.execute("SELECT pitch_id FROM links").fetchall() == [("1_1_1",)]


@pytest.mark.parametrize("rows", [
    [("1_1_1",1,10,999,SAVANT + PLAY)],
    [("1_1_1",1,999,20,SAVANT + PLAY)],
    [("1_1_1",1,10,20,"https://example.com/" + PLAY)],
    [("1_1_1",1,10,20,SAVANT + PLAY),("1_1_2",1,10,20,SAVANT + PLAY)],
    [("2_1_1",2,10,20,SAVANT + PLAY)],
])
def test_failure_preserves_previous_index(tmp_path, rows):
    engine, path, dest = fixture(tmp_path)
    dest.write_bytes(b"previous")
    write(path, rows)
    with pytest.raises((ValueError, sqlite3.IntegrityError)):
        build_index(engine, [path], dest, "local")
    assert dest.read_bytes() == b"previous"


def test_public_requires_verified_scope(tmp_path):
    engine, path, dest = fixture(tmp_path)
    with pytest.raises(ValueError):
        build_index(engine, [path], dest, "public")


def test_official_link_strict():
    assert official_play_id(SAVANT + PLAY.upper()) == PLAY
    with pytest.raises(ValueError):
        official_play_id(SAVANT + PLAY + "&extra=1")
