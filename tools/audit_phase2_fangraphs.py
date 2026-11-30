"""Read-only end-to-end audit of published FanGraphs MLB season snapshots.

Checks database copies of exported values, coverage, source SHA256 and full-season
filter protection. It does not assert that the source export itself is error-free.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app import create_app
from app.extensions import db
from app.models import FanGraphsSeason, HitterSeason
from app.services.fangraphs_published import FG_COLUMNS, _parse_number, read_season


def read_expected(path: Path, season: int):
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    records = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        columns = set(reader.fieldnames or [])
        if "mlbam_id" not in columns:
            raise ValueError(f"{path}: MLBAM IDs absent")
        if not (set(FG_COLUMNS) & columns):
            raise ValueError(f"{path}: no supported FanGraphs fields")
        for line, row in enumerate(reader, 2):
            s = int(row.get("Season") or row.get("season") or 0)
            if s != season:
                raise ValueError(f"{path}:{line}: expected season {season}, found {s}")
            pid = int(row["mlbam_id"])
            if pid <= 0 or pid in records:
                raise ValueError(f"{path}:{line}: invalid or duplicate MLBAM ID {pid}")
            stats = {key: _parse_number(row.get(col), column=col)
                     for col, key in FG_COLUMNS.items() if col in columns}
            records[pid] = stats
    return digest, records


def verify(season_files, as_of: str, source_url: str, check_api: bool = True):
    bad = []
    comparison_count = 0
    verified = {}

    def fail(kind, season=None, pid=None, detail=None):
        if len(bad) < 100:
            bad.append({"type": kind, "season": season, "mlbam_id": pid, "detail": detail})

    with create_app().app_context():
        snapshots = {(r.season, r.mlb_id): r for r in db.session.scalars(
            select(FanGraphsSeason).where(FanGraphsSeason.season.in_(season_files)))}
        hitter_seasons = set(db.session.execute(select(
            HitterSeason.season, HitterSeason.mlb_id
        ).where(HitterSeason.season.in_(season_files))).all())
        for season, filename in sorted(season_files.items()):
            path = Path(filename)
            checksum, expected = read_expected(path, season)
            observed_ids = {pid for s, pid in snapshots if s == season}
            expected_ids = set(expected)
            hitter_ids = {pid for s, pid in hitter_seasons if s == season}
            for pid in sorted(expected_ids - observed_ids):
                fail("missing_snapshot", season, pid)
            for pid in sorted(observed_ids - expected_ids):
                fail("unexpected_snapshot", season, pid)
            for pid in sorted(expected_ids - hitter_ids):
                fail("not_registered_hitter_season", season, pid)
            field_count = 0
            for pid, fields in expected.items():
                record = snapshots.get((season, pid))
                if record is None:
                    continue
                if record.file_sha256 != checksum:
                    fail("source_sha256_mismatch", season, pid)
                if record.source_url != source_url:
                    fail("source_url_mismatch", season, pid, str(record.source_url))
                if record.source_as_of != date.fromisoformat(as_of):
                    fail("as_of_date_mismatch", season, pid, str(record.source_as_of))
                actual = record.values_json or {}
                if set(actual) != set(fields):
                    fail("statistic_field_set_mismatch", season, pid,
                         {"expected": sorted(fields), "actual": sorted(actual)})
                for field, value in fields.items():
                    got = actual.get(field)
                    comparison_count += 1
                    field_count += 1
                    if value is None:
                        if got is not None:
                            fail("null_value_changed", season, pid, field)
                    elif not isinstance(got, (int, float)) or not math.isclose(
                        float(got), float(value), rel_tol=1e-12, abs_tol=1e-12
                    ):
                        fail("published_value_mismatch", season, pid,
                             {"field": field, "expected": value, "observed": got})
            verified[str(season)] = {
                "source_file": str(path),
                "source_sha256": checksum,
                "source_hitter_rows": len(expected),
                "database_snapshot_rows": len(observed_ids),
                "database_hitter_registry_rows": len(hitter_ids),
                "published_field_comparisons": field_count,
                "id_set_matches_database_snapshots": expected_ids == observed_ids,
                "id_set_matches_hitter_registry": expected_ids == hitter_ids,
            }
        scope_checks = {}
        if check_api:
            client = create_app().test_client()
            for season, filename in sorted(season_files.items()):
                ids = sorted(read_expected(Path(filename), season)[1])
                # Vary IDs rather than testing only one celebrity player.
                samples = sorted({ids[0], ids[len(ids)//2], ids[-1]}) if ids else []
                for pid in samples:
                    full = client.get(f"/api/v1/hitters/{pid}/stats?season={season}")
                    split_l = client.get(f"/api/v1/hitters/{pid}/stats?season={season}&pitcher_hand=L")
                    split_r = client.get(f"/api/v1/hitters/{pid}/stats?season={season}&pitcher_hand=R")
                    full_j = full.get_json(silent=True) or {}
                    left_j = split_l.get_json(silent=True) or {}
                    right_j = split_r.get_json(silent=True) or {}
                    statuses = [full_j.get("published_fangraphs", {}).get("status"),
                                left_j.get("published_fangraphs", {}).get("status"),
                                right_j.get("published_fangraphs", {}).get("status")]
                    codes = [full.status_code, split_l.status_code, split_r.status_code]
                    name = f"{season}/{pid}"
                    scope_checks[name] = {"http_codes": codes, "published_statuses": statuses}
                    if codes != [200, 200, 200]:
                        fail("stats_api_http_failure", season, pid, codes)
                    if statuses != ["published_full_season", "not_applicable_filtered_scope", "not_applicable_filtered_scope"]:
                        fail("published_scope_leakage", season, pid, statuses)

    return {
        "audit": "phase2_fangraphs_persisted_values_and_scope_v1",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_scope": "FanGraphs exported full season, not recalculated for any filters",
        "seasons": verified,
        "published_values_compared": comparison_count,
        "api_scope_samples": scope_checks,
        "failure_count_shown": len(bad),
        "failures": bad,
        "status": "FANGRAPHS_IMPORT_AND_SCOPE_PASS" if not bad else "FANGRAPHS_IMPORT_REVIEW_REQUIRED",
        "interpretation": "Database versus provided CSV identity, values and scope only; does not independently verify FanGraphs publication contents",
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--csv-2025", default="2025_fangraphs_mlbam_import_ready.csv")
    p.add_argument("--csv-2026", default="2026_fangraphs_mlbam_import_ready.csv")
    p.add_argument("--as-of", default="2026-11-23")
    p.add_argument("--source-url", default="https://www.fangraphs.com/leaders/major-league")
    p.add_argument("--output", default="phase2_fangraphs_import_audit.json")
    p.add_argument("--skip-api", action="store_true")
    a = p.parse_args()
    report = verify({2025: a.csv_2025, 2026: a.csv_2026}, a.as_of, a.source_url, not a.skip_api)
    Path(a.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"status": report["status"], "seasons": report["seasons"],
                      "published_values_compared": report["published_values_compared"],
                      "api_scope_samples": report["api_scope_samples"],
                      "failures": report["failures"][:10],
                      "report": a.output}, indent=2, ensure_ascii=False))
    if report["failures"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
