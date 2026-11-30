"""Safely prepare existing full-column Statcast ZIP caches for the Hitter Dashboard.

Archive contains compressed CSV chunks. This tool copies the nested .csv.gz files
without decompressing/recompressing, checks full-column headers, and refuses
unknown overlaps. If two chunks share a start date and the later end date fully
contains the earlier pitch-key set, only the longer/latest chunk is kept.

This does NOT certify the season as complete. Run hitter audit-cache and compare
against independent references before making a full-coverage claim.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import re
import shutil
import zipfile
from datetime import date
from pathlib import Path, PurePosixPath

NAME = re.compile(r"^statcast_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})\.csv\.gz$")
CORE = {"game_date", "game_pk", "at_bat_number", "pitch_number", "pitcher", "batter",
        "pitch_type", "description", "balls", "strikes", "stand", "p_throws",
        "game_type", "home_team", "away_team", "inning_topbot"}
HITTER = {"launch_speed", "launch_angle", "hc_x", "hc_y", "events", "bb_type",
          "estimated_ba_using_speedangle", "estimated_slg_using_speedangle",
          "estimated_woba_using_speedangle", "woba_value", "woba_denom",
          "bat_speed", "swing_length", "attack_angle", "swing_path_tilt",
          "attack_direction", "intercept_ball_minus_batter_pos_x_inches",
          "intercept_ball_minus_batter_pos_y_inches"}
KEY = ["game_pk", "at_bat_number", "pitch_number"]


def header(archive: zipfile.ZipFile, member: str) -> list[str]:
    with archive.open(member) as stream, gzip.GzipFile(fileobj=stream) as gz:
        return next(csv.reader([gz.readline().decode("utf-8-sig")]))


def pitch_keys(archive: zipfile.ZipFile, member: str) -> set[tuple[str, str, str]]:
    """Read only pitch natural keys to verify same-start overlap is a true subset."""
    keys = set()
    with archive.open(member) as stream, gzip.GzipFile(fileobj=stream) as gz:
        reader = csv.DictReader((line.decode("utf-8-sig") for line in gz))
        for row in reader:
            key = tuple(row.get(col, "") for col in KEY)
            if any(not item for item in key) or key in keys:
                raise ValueError(f"Invalid/duplicate pitch key within {member}: {key}")
            keys.add(key)
    return keys


def plan_archive(archive: zipfile.ZipFile) -> tuple[int, list[str], list[dict]]:
    parsed = []
    for member in archive.namelist():
        if member.endswith("/"):
            continue
        basename = PurePosixPath(member).name
        match = NAME.fullmatch(basename)
        if not match:
            raise ValueError(f"Unexpected archive entry; refusing extraction: {member}")
        start, end = (date.fromisoformat(item) for item in match.groups())
        if end < start or end.year != start.year:
            raise ValueError(f"Invalid cache interval: {member}")
        if len(PurePosixPath(member).parts) > 2 or ".." in PurePosixPath(member).parts:
            raise ValueError(f"Unsafe archive entry: {member}")
        required = CORE | HITTER
        columns = set(header(archive, member))
        if missing := required - columns:
            raise ValueError(f"Incomplete Statcast columns in {member}: {sorted(missing)}")
        parsed.append((start, end, member))
    if not parsed:
        raise ValueError("No Statcast .csv.gz chunks found in ZIP")
    years = {start.year for start, _, _ in parsed}
    if len(years) != 1:
        raise ValueError(f"Archive contains multiple seasons: {sorted(years)}")
    chosen = []
    skipped = []
    for start, end, member in sorted(parsed):
        candidates = [(s, e, m) for s, e, m in parsed if s == start]
        winner = max(candidates, key=lambda item: item[1])
        if member == winner[2]:
            chosen.append((start, end, member))
            continue
        if end >= winner[1]:
            raise ValueError(f"Ambiguous same-start interval: {member}")
        old_keys = pitch_keys(archive, member)
        new_keys = pitch_keys(archive, winner[2])
        if not old_keys.issubset(new_keys):
            raise ValueError(f"Later file lacks {len(old_keys-new_keys)} keys from {member}; manual reconciliation required")
        skipped.append({"obsolete": member, "preferred": winner[2],
                        "overlap_pitch_keys": len(old_keys),
                        "reason": "Fully contained natural pitch-key set; newer Statcast corrections preferred"})
    selected = sorted(chosen, key=lambda item: (item[0], item[1]))
    for (_, prev_end, prev_name), (next_start, _, next_name) in zip(selected, selected[1:]):
        if next_start <= prev_end:
            raise ValueError(f"Unreconciled overlap between {prev_name} and {next_name}")
    return years.pop(), [m for _, _, m in selected], skipped


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for block in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def prepare(archives: list[Path], destination: Path, *, check_only: bool = False) -> dict:
    report = {"archive_reports": [], "check_only": check_only,
              "note": "A prepared cache is not a certified complete season"}
    used_years = set()
    for archive_path in archives:
        if not archive_path.is_file():
            raise FileNotFoundError(archive_path)
        with zipfile.ZipFile(archive_path) as archive:
            year, selected, skipped = plan_archive(archive)
            if year in used_years:
                raise ValueError(f"Season {year} appears in more than one archive")
            used_years.add(year)
            report_row = {"year": year, "archive": str(archive_path),
                          "selected_chunks": len(selected), "skipped_overlaps": skipped,
                          "output_directory": str(destination / str(year))}
            if not check_only:
                target_dir = destination / str(year)
                target_dir.mkdir(parents=True, exist_ok=True)
                for member in selected:
                    output_path = target_dir / PurePosixPath(member).name
                    # Do not overwrite unrelated local archives, which may be newer.
                    if output_path.exists():
                        with archive.open(member) as stream:
                            expected_hash = hashlib.sha256()
                            for block in iter(lambda: stream.read(1024 * 1024), b""):
                                expected_hash.update(block)
                        if sha256(output_path) != expected_hash.hexdigest():
                            raise ValueError(f"Existing cache differs; refusing overwrite: {output_path}")
                        continue
                    with archive.open(member) as source, output_path.open("wb") as target:
                        shutil.copyfileobj(source, target)
            report["archive_reports"].append(report_row)
    if not check_only:
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "preparation_manifest.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path, nargs="+", help="2025.zip and/or 2026.zip")
    parser.add_argument("--destination", type=Path, default=Path("data/cache/statcast"))
    parser.add_argument("--check-only", action="store_true", help="Verify archives without copying files")
    args = parser.parse_args()
    print(json.dumps(prepare(args.archives, args.destination, check_only=args.check_only), indent=2))


if __name__ == "__main__":
    main()
