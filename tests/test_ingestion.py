from __future__ import annotations

import pandas as pd
import pytest

from app.services.hitter_queries import profile
from app.services.pitch_families import pitch_family
from app.services.source_audit import CORE_COLUMNS, HITTER_FEATURES, source_capabilities
from app.services.statcast_ingestion import SourceError, ingest_source, normalize_chunk


def sample_rows():
    common = {k: None for k in CORE_COLUMNS | HITTER_FEATURES}
    common.update(game_date="2026-05-01", game_pk=123456, at_bat_number=1,
                  pitcher=111111, batter=222222, balls=0, strikes=0, game_type="R",
                  stand="L", p_throws="R", home_team="BOS", away_team="NYY",
                  inning_topbot="top", player_name="Pitcher, Test", batter_name="Test Hitter")
    row1 = {**common, "pitch_number": 1, "pitch_type": "FF", "description": "foul_tip",
            "launch_speed": None, "launch_angle": None}
    row2 = {**common, "pitch_number": 2, "pitch_type": "SL", "description": "hit_into_play",
            "events": "single", "bb_type": "line_drive", "launch_speed": 100.0,
            "launch_angle": 19.0, "hc_x": 120.0, "hc_y": 100.0,
            "estimated_woba_using_speedangle": .530, "bat_speed": 72.3, "swing_length": 7.1}
    return pd.DataFrame([row1, row2])


def test_pitch_families_and_foul_tip():
    assert pitch_family("FF") == "Fastballs"
    assert pitch_family("FC") == "Fastballs"
    assert pitch_family("SL") == "Breaking Balls"
    assert pitch_family("FS") == "Offspeed"
    assert pitch_family("KN") == "Other/Unknown"
    _,_,p,_,_ = normalize_chunk(sample_rows())
    assert p[0]["is_whiff"] is True and p[0]["is_contact"] is False
    assert p[1]["is_bbe"] is True
    assert p[1]["hc_x"] == 120.0


def test_reduced_source_rejected():
    from app.services.statcast_ingestion import validate_header
    with pytest.raises(SourceError, match="Missing required Statcast columns"):
        validate_header(["game_date", "batter"])
    columns = list(CORE_COLUMNS | HITTER_FEATURES)
    assert source_capabilities(columns)["full_column_candidate"]


def test_ingest_idempotent_and_season_query(app, tmp_path):
    csv=tmp_path/"statcast_2026-05-01_2026-05-01.csv.gz"
    sample_rows().to_csv(csv,index=False,compression="gzip")
    with app.app_context():
        output=ingest_source(csv)
        assert output["regular_season_accepted"] == 2
        repeat=ingest_source(csv)
        assert repeat["status"] == "already_ingested"
        data=profile(222222,2026)
        assert data["pitch_count"] == 2
        assert data["games"] == 1
        assert data["field_coverage"]["hc_x"]["non_null"] == 1
        assert {x["family"]:x["pitches"] for x in data["pitch_families"]}["Breaking Balls"] == 1
        assert data["hitter"]["name"] == "Test Hitter"
