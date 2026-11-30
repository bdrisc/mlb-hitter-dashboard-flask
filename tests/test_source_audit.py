from __future__ import annotations

import pandas as pd

from app.services.source_audit import audit_sources, source_capabilities


def test_candidate_header_check():
    x=source_capabilities(["game_date","game_pk","batter"])
    assert "hc_x" in x["missing_hitter_features"]
    assert x["full_column_candidate"] is False


def test_audit_reports_uncertified(tmp_path):
    path=tmp_path/"statcast_2026-04-01_2026-04-01.csv.gz"
    pd.DataFrame([{"game_date":"2026-04-01","game_pk":1,"game_type":"R",
                   "at_bat_number":1,"pitch_number":1,"batter":4,"pitcher":5}]).to_csv(
                       path,index=False,compression="gzip")
    result=audit_sources([path])
    assert result["seasons"]["2026"]["unique_games"]==1
    assert result["seasons"]["2026"]["certified_complete"] is False
