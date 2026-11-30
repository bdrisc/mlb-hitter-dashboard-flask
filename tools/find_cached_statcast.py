"""Read-only scan for previously downloaded full-column 2025/2026 Statcast caches.

Run from the extracted hitter-dashboard repo:
    python tools/find_cached_statcast.py
    python tools/find_cached_statcast.py --root "C:\\Users\\brend\\Documents\\GitHub"

This scanner never downloads or modifies data; it prints candidate paths and columns.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
from pathlib import Path

CORE = {"game_date", "game_pk", "at_bat_number", "pitch_number", "batter", "pitcher", "game_type"}
HITTER = {"launch_speed", "launch_angle", "hc_x", "hc_y", "bat_speed", "swing_length",
          "estimated_ba_using_speedangle", "estimated_slg_using_speedangle",
          "estimated_woba_using_speedangle", "woba_value", "woba_denom"}


def roots():
    home = Path.home()
    return [
        home / "Documents/GitHub/mlb-pitch-intelligence-flask/data/cache/statcast",
        home / "Documents/GitHub/mlb-pitcher-dashboard-flask/data/cache/statcast",
        home / "Documents/GitHub/baseball-video-scouting/data/raw/statcast",
        home / "Documents/GitHub/mlb-pitch-intelligence-flask/data/cache",
        home / "Downloads/statcast_cache",
        home / "Downloads/hitter_reports/cache",
        home / "Downloads/statcast_hitter_scenario_outputs/cache",
        home / "Downloads/Respected_Plus_MLB_V1_Full_Package",
    ]


def columns(path):
    suffix=path.name.lower()
    if suffix.endswith(".parquet"):
        try:
            import pyarrow.parquet as pq
            return pq.ParquetFile(path).schema_arrow.names
        except ImportError:
            return None
    op = gzip.open if suffix.endswith(".gz") else open
    with op(path,"rt",encoding="utf-8-sig",newline="") as stream:
        return next(csv.reader(stream))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,action="append",help="Additional directory to search recursively")
    parser.add_argument("--max-files",type=int,default=4000)
    parser.add_argument("--output",type=Path,help="Optional JSON output")
    a=parser.parse_args()
    locations=[*roots(),*(a.root or [])]
    candidates=[];seen=set();searched=[]
    for root in locations:
        if not root.exists():
            continue
        searched.append(str(root))
        for path in (root.rglob("*") if root.is_dir() else [root]):
            if len(seen)>=a.max_files:
                break
            if not path.is_file() or not path.name.lower().endswith((".csv", ".csv.gz", ".parquet")):
                continue
            # Ignore tiny / non-Statcast CSVs; allow full Parquet and normal cached chunks.
            if path.stat().st_size < 10_000:
                continue
            key=str(path.resolve()).lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                cols=columns(path)
                if cols is None:
                    candidates.append(dict(path=str(path), status="requires_pyarrow", bytes=path.stat().st_size))
                    continue
                if not CORE.issubset(cols):
                    continue
                missing=sorted(HITTER-set(cols))
                candidates.append(dict(path=str(path),status="full_column_candidate" if not missing else "reduced_columns",
                    bytes=path.stat().st_size,column_count=len(cols),missing_hitter_columns=missing,
                    has_2025=("2025" in str(path)),has_2026=("2026" in str(path))))
            except Exception as exc:
                candidates.append(dict(path=str(path),status="unreadable",reason=str(exc)))
    candidates.sort(key=lambda d:(d.get("status")!="full_column_candidate",not d.get("has_2025"),d.get("path","")))
    report={"searched_existing_roots":searched,"candidate_count":len(candidates),"candidates":candidates,
       "note":"Columns, not games and row-level completeness, are checked. For full audits use flask --app wsgi hitter audit-cache."}
    output=json.dumps(report,indent=2)
    if a.output:
        a.output.write_text(output,encoding="utf-8")
        print("Wrote",a.output)
    else:
        print(output)

if __name__=="__main__":main()
