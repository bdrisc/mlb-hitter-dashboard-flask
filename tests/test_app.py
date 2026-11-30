from __future__ import annotations

from pathlib import Path

from app.services.statcast_ingestion import seed_registry

SEED = Path(__file__).resolve().parents[1] / "data" / "seed_hitter_registry_2025_2026.csv"


def test_live_and_readiness(client):
    assert client.get("/api/v1/live").json["status"] == "ok"
    assert client.get("/api/v1/ready").json["status"] == "ready"
    assert client.get("/hitter-dashboard").status_code == 200
    assert client.get("/savant-card").status_code == 200


def test_empty_coverage_is_honest(client):
    r = client.get("/api/v1/coverage")
    assert r.status_code == 200
    assert r.json["pitch_count"] == 0
    assert r.json["status"] == "no_statcast_ingested"


def test_seed_search_and_no_invented_pitch_data(app, client):
    with app.app_context():
        result = seed_registry(SEED)
        assert result["players"] >= 450
        assert result["statcast_pitches_imported"] == 0
    hitters = client.get("/api/v1/hitters?season=2026&limit=3000").json["hitters"]
    assert len(hitters) >= 400
    player = hitters[0]
    profile = client.get(f"/api/v1/hitters/{player['mlbam_id']}/profile?season=2026")
    assert profile.status_code == 200
    assert profile.json["pitch_count"] == 0
    assert profile.json["has_statcast_pitches"] is False
    assert all(x["pitches"] == 0 for x in profile.json["pitch_families"])
    assert client.get("/api/v1/coverage").json["pitch_count"] == 0


def test_validation(client):
    assert client.get("/api/v1/hitters?season=bad").status_code == 400
    assert client.get("/api/v1/hitters?limit=99999").status_code == 400
    assert client.get("/api/v1/hitters/987654321/profile").status_code == 404
