"""Bounded-memory, idempotent, regular-season Statcast ingestion.

The first Phase 1 release refuses incomplete-column files by default.
All inserts/updates for a source file commit together or roll back together.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.extensions import db
from app.models import Game, HitterSeason, IngestionRun, Pitch, Player
from app.services.pitch_families import pitch_family
from app.services.source_audit import CORE_COLUMNS, HITTER_FEATURES, file_sha256, source_capabilities, source_columns

from app.services.statcast_definitions import SWING, WHIFF, CONTACT, IN_PLAY

NUMERIC_FLOATS = [
    "release_speed", "release_spin_rate", "plate_x", "plate_z", "sz_top", "sz_bot",
    "launch_speed", "launch_angle", "hit_distance_sc", "hc_x", "hc_y",
    "estimated_ba_using_speedangle", "estimated_slg_using_speedangle",
    "estimated_woba_using_speedangle", "woba_value", "woba_denom", "delta_run_exp",
    "bat_speed", "swing_length", "attack_angle", "swing_path_tilt",
    "attack_direction", "intercept_ball_minus_batter_pos_x_inches",
    "intercept_ball_minus_batter_pos_y_inches",
]
NUMERIC_INTS = ["game_pk", "pitcher", "batter", "at_bat_number", "pitch_number",
                "inning", "balls", "strikes", "outs_when_up", "zone", "launch_speed_angle",
                "on_1b", "on_2b", "on_3b", "bat_score", "fld_score"]
OPTIONAL_TEXT = ["player_name", "batter_name", "pitch_name", "events", "bb_type",
                 "inning_topbot", "home_team", "away_team", "stand", "p_throws"]


class SourceError(ValueError):
    pass


def _maybe_text(v):
    if v is None or pd.isna(v):
        return None
    s = str(v).strip()
    return s if s else None


def _display_name(value):
    text = _maybe_text(value)
    if not text:
        return None
    if "," in text:
        last, first = text.split(",", 1)
        return f"{first.strip()} {last.strip()}".strip()
    return text


def _optional_float(value):
    if value is None or pd.isna(value):
        return None
    number = float(value)
    if not pd.notna(number) or number in (float("inf"), -float("inf")):
        return None
    return number


def _optional_int(value):
    if value is None or pd.isna(value):
        return None
    number = float(value)
    if not number.is_integer():
        raise SourceError(f"Non-integer value in integer column: {value!r}")
    return int(number)


def validate_header(columns: list[str], *, allow_partial: bool = False) -> dict:
    result = source_capabilities(columns)
    missing_core = result["missing_core_columns"]
    if missing_core:
        raise SourceError("Missing required Statcast columns: " + ", ".join(missing_core))
    if not allow_partial and result["missing_hitter_features"]:
        raise SourceError("Not a full-column hitter source. Missing: " +
                          ", ".join(result["missing_hitter_features"]) +
                          ". Use --allow-partial only for intentionally limited development data.")
    return result


def normalize_chunk(raw: pd.DataFrame) -> tuple[list[dict], list[dict], list[dict], list[dict], int]:
    """Return player/game/pitch/hitter-season records, plus postseason rows omitted."""
    if raw.empty:
        return [], [], [], [], 0
    validate_header(list(raw.columns), allow_partial=True)
    d = raw.copy()
    for col in NUMERIC_FLOATS + NUMERIC_INTS + OPTIONAL_TEXT:
        if col not in d:
            d[col] = None
    d = d.loc[d.game_type.astype("string").eq("R")].copy()
    rejected = len(raw) - len(d)
    if d.empty:
        return [], [], [], [], rejected
    for col in ["game_pk", "pitcher", "batter", "at_bat_number", "pitch_number", "balls", "strikes"]:
        d[col] = pd.to_numeric(d[col], errors="coerce")
        if d[col].isna().any() or (d[col] % 1).ne(0).any():
            raise SourceError(f"Invalid values in required field {col}")
    if not d.balls.between(0, 3).all() or not d.strikes.between(0, 2).all():
        raise SourceError("Invalid pitch count (balls/strikes)")
    if d[["pitcher", "batter"]].le(0).any().any():
        raise SourceError("Invalid MLBAM player IDs")
    dates = pd.to_datetime(d.game_date, errors="coerce")
    if dates.isna().any():
        raise SourceError("Invalid game_date")
    d["date_obj"] = dates.dt.date
    d["year"] = dates.dt.year
    players = {}
    games = {}
    pitches = {}
    seasons = {}
    for row in d.to_dict(orient="records"):
        game_pk = int(row["game_pk"])
        pitcher = int(row["pitcher"])
        batter = int(row["batter"])
        at_bat = int(row["at_bat_number"])
        pitch_number = int(row["pitch_number"])
        desc = (_maybe_text(row.get("description")) or "").lower()
        type_code = (_maybe_text(row.get("pitch_type")) or "UN").upper()
        name = _display_name(row.get("player_name"))
        # Savant player_name is the PITCHER. Only batter_name is eligible for hitter names.
        p = players.setdefault(pitcher, {"mlb_id": pitcher, "player_name": None,
                                        "name_source": None, "bats": None, "throws": None})
        if name:
            p["player_name"] = name
            p["name_source"] = "statcast_pitcher"
        if _maybe_text(row.get("p_throws")) in ("R", "L"):
            p["throws"] = row["p_throws"]
        hitter = players.setdefault(batter, {"mlb_id": batter, "player_name": None,
                                              "name_source": None, "bats": None, "throws": None})
        bname = _display_name(row.get("batter_name"))
        if bname:
            hitter["player_name"] = bname
            hitter["name_source"] = "statcast_batter_name"
        yr = int(row["year"])
        seasons[batter, yr] = {"mlb_id": batter, "season": yr, "source": "statcast"}
        games[game_pk] = {"game_pk": game_pk, "game_date": row["date_obj"],
                          "season": yr, "game_type": "R",
                          "home_team": _maybe_text(row.get("home_team")),
                          "away_team": _maybe_text(row.get("away_team"))}
        base = {"pitch_id": f"{game_pk}_{at_bat}_{pitch_number}",
                "game_pk": game_pk, "pitcher_id": pitcher, "batter_id": batter,
                "at_bat_number": at_bat, "pitch_number": pitch_number,
                "pitch_type": type_code, "pitch_family": pitch_family(type_code),
                "pitch_name": _maybe_text(row.get("pitch_name")),
                "inning_half": _maybe_text(row.get("inning_topbot")),
                "batter_side": _maybe_text(row.get("stand")),
                "pitcher_throws": _maybe_text(row.get("p_throws")),
                "description": desc or None,
                "events": _maybe_text(row.get("events")),
                "bb_type": _maybe_text(row.get("bb_type")),
                "is_swing": desc in SWING,
                "is_whiff": desc in WHIFF,
                "is_contact": desc in CONTACT,
                "is_bbe": desc in IN_PLAY or _maybe_text(row.get("bb_type")) is not None,
                }
        for col in NUMERIC_FLOATS:
            base[col] = _optional_float(row.get(col))
        for col in ["inning", "balls", "strikes", "outs_when_up", "zone",
                    "launch_speed_angle", "on_1b", "on_2b", "on_3b", "bat_score", "fld_score"]:
            base[col] = _optional_int(row.get(col))
        key = (game_pk, at_bat, pitch_number)
        if key in pitches:
            raise SourceError(f"Duplicate natural pitch key inside source chunk: {key}")
        pitches[key] = base
    return list(players.values()), list(games.values()), list(pitches.values()), list(seasons.values()), rejected


def _insert(table, records, *, preserve_non_null: bool = True, override: dict | None = None):
    """Bound bind-parameter count, particularly for SQLite's SQL variable limit."""
    if not records:
        return
    # Flask-SQLAlchemy 3.x uses a scoped Session; .bind can be None even
    # when the application has a configured default engine.
    dialect = db.session.get_bind().dialect.name
    if dialect not in {"postgresql", "sqlite"}:
        raise SourceError(f"Unsupported SQL backend for upsert: {dialect}")
    primary = {c.name for c in table.primary_key.columns}
    max_rows = max(1, min(300, 12000 // len(records[0])))
    for start in range(0, len(records), max_rows):
        batch = records[start:start + max_rows]
        stmt = (postgres_insert(table) if dialect == "postgresql" else sqlite_insert(table)).values(batch)
        updates = {}
        for col in table.columns:
            if col.name in primary or col.name not in batch[0]:
                continue
            incoming = stmt.excluded[col.name]
            updates[col.name] = (func.coalesce(incoming, col) if preserve_non_null and col.nullable else incoming)
        if override:
            updates.update(override(stmt, table) if callable(override) else override)
        stmt = stmt.on_conflict_do_update(index_elements=list(primary), set_=updates)
        db.session.execute(stmt)


def _read_chunks(path: Path, chunksize: int):
    if path.name.lower().endswith(".parquet"):
        try:
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise SourceError("Reading parquet requires: pip install pyarrow") from exc
        yield from (batch.to_pandas() for batch in pq.ParquetFile(path).iter_batches(batch_size=chunksize))
    else:
        yield from pd.read_csv(path, chunksize=chunksize, low_memory=False)


def ingest_source(path: Path, *, batch_size: int = 2500, allow_partial: bool = False, force: bool = False) -> dict:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise SourceError(f"Source does not exist: {path}")
    columns = source_columns(path)
    check = validate_header(columns, allow_partial=allow_partial)
    sha = file_sha256(path)
    if not force and db.session.scalar(select(IngestionRun.id).where(
            IngestionRun.source_sha256 == sha, IngestionRun.status == "succeeded")):
        return {"status": "already_ingested", "sha256": sha, "path": str(path)}
    count = skipped = accepted = 0
    seen_keys: set[str] = set()
    try:
        for frame in _read_chunks(path, batch_size):
            count += len(frame)
            p, g, pitches, seasons, rejected = normalize_chunk(frame)
            skipped += rejected
            accepted += len(pitches)
            # Detect duplicates across separate chunks of the *same* source file.
            incoming_keys = {rec["pitch_id"] for rec in pitches}
            overlap = seen_keys.intersection(incoming_keys)
            if overlap:
                raise SourceError(f"Source file repeats pitch IDs across chunks (example: {next(iter(overlap))})")
            seen_keys.update(incoming_keys)
            _insert(Player.__table__, p, override=lambda stmt, table: {
                "name_source": func.coalesce(stmt.excluded.name_source, table.c.name_source),
            })
            _insert(Game.__table__, g)
            _insert(Pitch.__table__, pitches)
            _insert(HitterSeason.__table__, seasons, preserve_non_null=False)
        db.session.add(IngestionRun(
            source_file=str(path), source_sha256=sha, status="succeeded",
            source_rows=count, accepted_rows=accepted, rejected_rows=skipped,
            columns_present=json.dumps(sorted(columns)), completed_at=datetime.now(timezone.utc),
        ))
        db.session.commit()
    except Exception as exc:
        db.session.rollback()
        db.session.add(IngestionRun(
            source_file=str(path), source_sha256=sha, status="failed",
            source_rows=count, accepted_rows=0, rejected_rows=skipped,
            columns_present=json.dumps(sorted(columns)), error_message=str(exc),
            completed_at=datetime.now(timezone.utc),
        ))
        db.session.commit()
        raise
    return {"status": "succeeded", "sha256": sha, "path": str(path),
            "source_rows": count, "regular_season_accepted": accepted,
            "non_regular_season_skipped": skipped,
            "source_quality": check, "note": "Overlapping chunks upsert the same pitch IDs; accepted is not total new pitches."}


def seed_registry(path: Path) -> dict:
    """Import only real player IDs/names and season *presence* from audited Swing+ CSV.

    Never present source pitches_seen/PA as imported Statcast data.
    """
    data = pd.read_csv(path, low_memory=False)
    if {"year", "mlbam_id", "player_name"}.issubset(data):
        data = data.rename(columns={"year": "season"})
    if {"year", "batter_id", "stand", "batter", "name_resolved"}.issubset(data):
        data = data.rename(columns={"year": "season", "batter_id": "mlbam_id", "batter": "player_name"})
        data["player_name"] = data["player_name"].where(data.name_resolved.astype(bool), None)
    if not {"season", "mlbam_id", "player_name"}.issubset(data):
        raise SourceError("Registry requires season, mlbam_id and player_name columns")
    data = data.loc[data.season.isin([2025, 2026])]
    players = {}
    seasons = {}
    for row in data.itertuples(index=False):
        pid, year = int(row.mlbam_id), int(row.season)
        name = _maybe_text(row.player_name)
        player = players.setdefault(pid, {"mlb_id": pid, "player_name": None,
                                          "name_source": None, "bats": None, "throws": None})
        if name:
            player["player_name"] = name
            player["name_source"] = "swing_source"
        seasons[pid, year] = {"mlb_id": pid, "season": year, "source": "swing_source_seed"}
    _insert(Player.__table__, list(players.values()))
    _insert(HitterSeason.__table__, list(seasons.values()), preserve_non_null=False)
    db.session.commit()
    return {"players": len(players), "player_seasons": len(seasons),
            "source": str(path), "statcast_pitches_imported": 0}
