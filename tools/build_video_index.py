"""Build and audit a 2026 hitter video sidecar without modifying the source database."""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url

from app.models import Game, Pitch
from app.services.video_index import SCHEMA, official_play_id
from app.services.public_snapshot import read_only_url, verified_manifest, require_parity_seal, sha256


def build_index(engine, paths, destination: Path, scope: str, expected_cohort=None, snapshot_hash=None) -> dict:
    if scope not in {'local', 'public'}:
        raise ValueError('Invalid scope')
    if scope == 'public' and (expected_cohort is None or len(expected_cohort) not in (50, 100) or not snapshot_hash):
        raise ValueError('Public scope requires verified cohort and snapshot hash')
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=destination.parent, suffix=".tmp")
    os.close(fd)
    temp = Path(temp_name)
    counts = {"source_rows": 0, "linked": 0, "outside_scope": 0, "duplicates": 0}
    try:
        with engine.connect() as source, closing(sqlite3.connect(temp)) as target:
            if source.dialect.name == "postgresql":
                source.execute(text("SET TRANSACTION READ ONLY"))
            totals = dict(source.execute(
                select(Pitch.batter_id, func.count(Pitch.pitch_id))
                .join(Game, Game.game_pk == Pitch.game_pk)
                .where(Game.season == 2026).group_by(Pitch.batter_id)
            ).all())
            if scope == "public":
                seasons = set(source.execute(select(Game.season).distinct()).scalars())
                if seasons != {2026} or set(totals) != set(expected_cohort):
                    raise ValueError("Public scope differs from verified hitter cohort")
            target.executescript(SCHEMA)
            target.executemany(
                "INSERT INTO metadata VALUES (?, ?)", [("scope", scope), ("version", "1"), ("dashboard", "hitter"), ("season", "2026"), ("snapshot_sha256", snapshot_hash or "")]
            )

            def process(batch):
                stored = {
                    row.pitch_id: (row.game_pk, row.pitcher_id, row.batter_id)
                    for row in source.execute(
                        select(Pitch.pitch_id, Pitch.game_pk, Pitch.pitcher_id, Pitch.batter_id)
                        .join(Game, Game.game_pk == Pitch.game_pk)
                        .where(Pitch.pitch_id.in_(list(batch)), Game.season == 2026)
                    )
                }
                for pitch_id, identity in batch.items():
                    if pitch_id not in stored:
                        counts["outside_scope"] += 1
                        continue
                    if stored[pitch_id] != identity[:3]:
                        raise ValueError(f"Dashboard identity mismatch: {pitch_id}")
                    old = target.execute(
                        "SELECT game_pk, pitcher_id, batter_id, play_id FROM links "
                        "WHERE pitch_id = ?",
                        (pitch_id,),
                    ).fetchone()
                    if old:
                        if old != identity:
                            raise ValueError(f"Conflicting video links: {pitch_id}")
                        counts["duplicates"] += 1
                        continue
                    target.execute(
                        "INSERT INTO links VALUES (?, ?, ?, ?, ?)", (pitch_id, *identity)
                    )
                    counts["linked"] += 1

            for path in paths:
                with open(path, newline="", encoding="utf-8-sig") as stream:
                    reader = csv.DictReader(stream)
                    required = {"pitch_id", "game_pk", "pitcher", "batter", "video_url"}
                    if not required.issubset(reader.fieldnames or []):
                        raise ValueError(f"Missing required video-link fields: {path}")
                    batch = {}
                    for row in reader:
                        counts["source_rows"] += 1
                        pitch_id = row["pitch_id"]
                        identity = (
                            int(row["game_pk"]),
                            int(row["pitcher"]),
                            int(row["batter"]),
                            official_play_id(row["video_url"]),
                        )
                        if pitch_id in batch:
                            if batch[pitch_id] != identity:
                                raise ValueError(f"Conflicting video links: {pitch_id}")
                            counts["duplicates"] += 1
                        batch[pitch_id] = identity
                        if len(batch) >= 1000:
                            process(batch)
                            batch.clear()
                    if batch:
                        process(batch)
            if not counts["linked"]:
                raise ValueError("No matching links; refusing to replace the index")
            linked_by_hitter = dict(target.execute("SELECT batter_id, count(*) FROM links GROUP BY batter_id"))
            coverage = [
                {"batter_id": batter, "pitches": total, "linked": linked_by_hitter.get(batter, 0)}
                for batter, total in sorted(totals.items())
            ]
            counts.update(
                dashboard_pitches=sum(totals.values()), hitters=len(totals),
                hitters_with_links=len(linked_by_hitter),
                unlinked_pitches=sum(totals.values()) - counts["linked"],
            )
            counts["coverage_pct"] = round(100 * counts["linked"] / counts["dashboard_pitches"], 4)
            target.commit()
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)
    return {"scope": scope, "season": 2026, **counts, "output": str(destination), "snapshot_sha256": snapshot_hash, "by_hitter": coverage}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=["local", "public"], required=True)
    parser.add_argument("--links", nargs="+", required=True, help="Matched CSV paths or globs")
    parser.add_argument("--database", type=Path, help="Explicit local SQLite database path (read-only)")
    parser.add_argument("--snapshot-dir", type=Path, default=Path("public_release_verified"))
    args = parser.parse_args()
    load_dotenv()
    paths = sorted({p for pattern in args.links for p in glob.glob(pattern, recursive=True)})
    if not paths:
        parser.error("No matching CSVs found")
    expected_cohort = None
    snapshot_hash = None
    if args.scope == "public":
        if args.database:
            parser.error("Public scope must use --snapshot-dir, not --database")
        folder, manifest = verified_manifest(args.snapshot_dir)
        require_parity_seal(folder)
        expected_cohort = {row["mlbam_id"] for row in manifest["cohort"]}
        snapshot_hash = sha256(folder / "hitter_demo.sqlite3")
        raw = read_only_url(folder / "hitter_demo.sqlite3")
        destination = Path("outputs/public_video_links.candidate.sqlite3")
    else:
        destination = Path("outputs/video_links.sqlite3")
        raw = read_only_url(args.database) if args.database else os.environ.get("DATABASE_URL")
        if not raw:
            raw = read_only_url(Path("instance/hitter_dashboard.sqlite3"))
        if raw.startswith("postgres://"):
            raw = raw.replace("postgres://", "postgresql+psycopg://", 1)
        elif raw.startswith("postgresql://"):
            raw = raw.replace("postgresql://", "postgresql+psycopg://", 1)
        url = make_url(raw)
        if url.get_backend_name() == "sqlite" and not args.database and os.environ.get("DATABASE_URL"):
            if not url.database or url.database == ":memory:" or url.database.startswith("file:"):
                parser.error("Use --database with an explicit SQLite file path")
            raw = read_only_url(Path(url.database))
        elif url.get_backend_name() == "postgresql":
            if url.host not in {"localhost", "127.0.0.1", "::1"}:
                parser.error("Local scope requires loopback PostgreSQL")
        elif url.get_backend_name() != "sqlite":
            parser.error("Unsupported database backend")
    engine = create_engine(raw)
    try:
        if args.scope == "local":
            with engine.connect() as conn:
                if conn.dialect.name == "postgresql":
                    conn.execute(text("SET TRANSACTION READ ONLY"))
                seasons = dict(conn.execute(
                    select(Game.season, func.count(func.distinct(Pitch.batter_id)))
                    .join(Pitch, Pitch.game_pk == Game.game_pk).group_by(Game.season)
                ).all())
                if set(seasons) != {2025, 2026} or seasons[2026] <= 50:
                    parser.error("Expected full local 2025–2026 hitter database, not a public snapshot")
        report = build_index(engine, paths, destination, args.scope, expected_cohort, snapshot_hash)
        report_path = destination.with_suffix(".coverage.json")
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in report.items() if k != "by_hitter"} | {
            "coverage_report": str(report_path), "source_files": len(paths),
            "note": "Official page match is not proof of playable video."
        }, indent=2))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
