"""Auditable source readiness; game counts alone never certify pitch completeness."""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Iterable

CORE_COLUMNS = frozenset({
    "game_date", "game_pk", "at_bat_number", "pitch_number", "pitcher", "batter",
    "pitch_type", "description", "balls", "strikes", "stand", "p_throws",
    "game_type", "home_team", "away_team", "inning_topbot",
})
HITTER_FEATURES = frozenset({
    "launch_speed", "launch_angle", "hc_x", "hc_y", "events", "bb_type",
    "estimated_ba_using_speedangle", "estimated_slg_using_speedangle",
    "estimated_woba_using_speedangle", "woba_value", "woba_denom", "bat_speed", "swing_length",
})
EXPECTED_GAMES = {2025: 2430, 2026: 2429}
REFERENCE_PITCH_ROWS = {2025: 712528, 2026: 716792}


def source_capabilities(columns: Iterable[str]) -> dict:
    present = set(columns)
    return {
        "core_columns_present": sorted(CORE_COLUMNS & present),
        "missing_core_columns": sorted(CORE_COLUMNS - present),
        "hitter_features_present": sorted(HITTER_FEATURES & present),
        "missing_hitter_features": sorted(HITTER_FEATURES - present),
        "full_column_candidate": not (CORE_COLUMNS - present or HITTER_FEATURES - present),
    }


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def is_statcast_file(path: Path) -> bool:
    return path.name.lower().endswith((".csv", ".csv.gz", ".parquet"))


def source_columns(path: Path) -> list[str]:
    if path.name.lower().endswith(".parquet"):
        try:
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise RuntimeError("Parquet header inspection requires: pip install pyarrow") from exc
        return pq.ParquetFile(path).schema_arrow.names
    opener = gzip.open if path.name.lower().endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as f:
        return next(csv.reader(f))


def discover_sources(root: Path) -> list[Path]:
    root = root.expanduser()
    if root.is_file():
        return [root] if is_statcast_file(root) else []
    if not root.is_dir():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file() and is_statcast_file(p))


def audit_sources(paths: Iterable[Path], *, read_rows: bool = True, chunksize: int = 25_000) -> dict:
    """Stream actual data; count unique pitch IDs, games and field availability.

    The audit holds the pitch-key set in memory (~1M IDs per season). It never
    assumes that a matching game count means pitch or measurement completeness.
    """
    import pandas as pd

    files = []
    summary = defaultdict(lambda: {
        "source_rows": 0, "unique_games": set(), "dates": set(), "files": 0,
        "pitch_keys": set(), "keys_checked": False, "duplicate_pitch_rows": 0,
        "invalid_pitch_keys": 0, "field_non_null": Counter(), "field_available_rows": Counter(),
    })
    keys = ("game_pk", "at_bat_number", "pitch_number")
    optional = set(HITTER_FEATURES)
    for path in paths:
        info = {"path": str(path), "bytes": path.stat().st_size}
        try:
            columns = source_columns(path)
            info["column_count"] = len(columns)
            info.update(source_capabilities(columns))
            info["rows_by_season"] = {}
            if read_rows and {"game_date", "game_pk"}.issubset(columns):
                usecols = [c for c in ("game_date", "game_pk", "game_type", "at_bat_number", "pitch_number",
                    *sorted(optional)) if c in columns]
                if path.name.lower().endswith(".parquet"):
                    import pyarrow.parquet as pq
                    batch_iter = (batch.to_pandas() for batch in pq.ParquetFile(path).iter_batches(
                        batch_size=chunksize, columns=usecols))
                else:
                    batch_iter = pd.read_csv(path, usecols=usecols, chunksize=chunksize, low_memory=False)
                rows = Counter()
                games = defaultdict(set)
                ranges = defaultdict(set)
                duplicates = Counter()
                for frame in batch_iter:
                    if "game_type" in frame:
                        frame = frame[frame.game_type.astype(str).eq("R")]
                    years = pd.to_datetime(frame.game_date, errors="coerce").dt.year
                    for yr, group in frame.groupby(years):
                        if pd.isna(yr):
                            continue
                        y = int(yr)
                        rows[y] += len(group)
                        games[y].update(int(v) for v in group.game_pk.dropna().unique())
                        ranges[y].update(str(v)[:10] for v in group.game_date.dropna().unique())
                        state = summary[y]
                        for col in optional & set(group.columns):
                            state["field_available_rows"][col] += len(group)
                            state["field_non_null"][col] += int(group[col].notna().sum())
                        if set(keys).issubset(group.columns):
                            state["keys_checked"] = True
                            numeric = group[list(keys)].apply(pd.to_numeric, errors="coerce")
                            valid = numeric.notna().all(axis=1) & numeric.ge(0).all(axis=1)
                            invalid = int((~valid).sum())
                            state["invalid_pitch_keys"] += invalid
                            if valid.any():
                                good = numeric.loc[valid].astype("int64")
                                identifiers = (good.game_pk.astype(str) + "_" +
                                               good.at_bat_number.astype(str) + "_" +
                                               good.pitch_number.astype(str)).tolist()
                                for key in identifiers:
                                    if key in state["pitch_keys"]:
                                        state["duplicate_pitch_rows"] += 1
                                        duplicates[y] += 1
                                    else:
                                        state["pitch_keys"].add(key)
                for yr, count in rows.items():
                    state = summary[yr]
                    state["source_rows"] += count
                    state["unique_games"].update(games[yr])
                    state["dates"].update(ranges[yr])
                    state["files"] += 1
                    info["rows_by_season"][str(yr)] = {
                        "rows": count, "games": len(games[yr]),
                        "duplicate_pitch_rows_against_prior_files": duplicates[yr],
                        "first_date": min(ranges[yr]) if ranges[yr] else None,
                        "last_date": max(ranges[yr]) if ranges[yr] else None,
                    }
            info["status"] = "audited" if read_rows else "headers_only"
        except Exception as exc:
            info["status"] = "error"
            info["error"] = f"{type(exc).__name__}: {exc}"
        files.append(info)

    coverage = {}
    for yr, d in sorted(summary.items()):
        expected = EXPECTED_GAMES.get(yr)
        coverage[str(yr)] = {
            "sum_source_rows_not_deduped": d["source_rows"],
            "unique_pitch_keys": len(d["pitch_keys"]) if d["keys_checked"] else None,
            "duplicate_pitch_rows_across_files_or_chunks": d["duplicate_pitch_rows"] if d["keys_checked"] else None,
            "invalid_pitch_keys": d["invalid_pitch_keys"] if d["keys_checked"] else None,
            "unique_games": len(d["unique_games"]),
            "expected_games": expected,
            "game_count_matches_reference": len(d["unique_games"]) == expected if expected else None,
            "reference_pitch_rows_not_exact_target": REFERENCE_PITCH_ROWS.get(yr),
            "field_non_null": dict(d["field_non_null"]),
            "field_available_rows": dict(d["field_available_rows"]),
            "files_with_year": d["files"],
            "first_date": min(d["dates"]) if d["dates"] else None,
            "last_date": max(d["dates"]) if d["dates"] else None,
            "certified_complete": False,
            "caveat": "Unique keys, game counts and field availability must be reconciled to a complete authoritative source before certification.",
        }
    return {"files": files, "seasons": coverage, "file_count": len(files)}
