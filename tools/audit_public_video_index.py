"""Verify candidate public links against the sealed snapshot and full local index.

Read-only audit. Does not stage, upload, or change the source database.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from app.services.public_snapshot import verified_manifest, require_parity_seal, sha256
from app.services.video_index import PLAY_ID


def connect(path):
    return sqlite3.connect(Path(path).resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def audit(snapshot_dir, candidate, local):
    folder, manifest = verified_manifest(snapshot_dir)
    require_parity_seal(folder)
    cohort = {p["mlbam_id"]: p["pitch_rows"] for p in manifest["cohort"]}
    dbfile = folder / "hitter_demo.sqlite3"
    digest = sha256(dbfile)
    with closing(connect(dbfile)) as snapshot, closing(connect(candidate)) as public, closing(connect(local)) as full:
        metadata = dict(public.execute("SELECT key,value FROM metadata"))
        check(metadata == {"scope":"public","version":"1","dashboard":"hitter","season":"2026","snapshot_sha256":digest},
              "Public metadata or snapshot hash mismatch")
        check(dict(full.execute("SELECT key,value FROM metadata")) ==
              {"scope":"local","version":"1","dashboard":"hitter","season":"2026","snapshot_sha256":""},
              "Local video index metadata mismatch")
        check(public.execute("PRAGMA integrity_check").fetchone() == ("ok",), "Public SQLite integrity failure")
        check(set(public.execute("SELECT name FROM sqlite_master WHERE type='table'")) ==
              {("links",),("metadata",)}, "Unexpected public tables")
        check([r[1] for r in public.execute("PRAGMA table_info(links)")] ==
              ["pitch_id","game_pk","pitcher_id","batter_id","play_id"], "Unexpected public columns")
        pitches = {r[0]:r[1:] for r in snapshot.execute(
            "SELECT p.pitch_id,p.game_pk,p.pitcher_id,p.batter_id FROM pitches p JOIN games g ON g.game_pk=p.game_pk WHERE g.season=2026")}
        from collections import Counter
        check(Counter(v[2] for v in pitches.values()) == cohort, "Snapshot physical cohort differs from manifest")
        check(len(pitches) == sum(cohort.values()) == 133222, "Unexpected snapshot physical pitch count")
        actual = {r[0]:r[1:] for r in public.execute("SELECT pitch_id,game_pk,pitcher_id,batter_id,play_id FROM links")}
        expected = {}
        for pid, game, pitcher, batter, play in full.execute(
            "SELECT pitch_id,game_pk,pitcher_id,batter_id,play_id FROM links"):
            if pid in pitches:
                check(pitches[pid] == (game,pitcher,batter), "Local video/snapshot identity mismatch: "+pid)
                expected[pid] = (game,pitcher,batter,play)
        check(actual == expected, "Public index differs from exact local-link intersection")
        check(all(PLAY_ID.fullmatch(v[3]) and v[:3] == pitches.get(k) for k,v in actual.items()),
              "Invalid play ID or pitch identity")
        check(len({v[3] for v in actual.values()}) == len(actual), "Duplicate play IDs")
        counts = Counter(v[2] for v in actual.values())
        check(set(counts)==set(cohort), "Missing or additional public hitters")
        rows = [{"batter_id":k,"pitches":n,"linked":counts[k],"coverage_pct":round(100*counts[k]/n,4)}
                for k,n in sorted(cohort.items())]
    return {"status":"PUBLIC_VIDEO_INDEX_PASS","season":2026,"hitters":len(cohort),
            "hitters_with_links":len(counts),"snapshot_pitches":len(pitches),"linked":len(actual),
            "unlinked":len(pitches)-len(actual),"coverage_pct":round(100*len(actual)/len(pitches),4),
            "exact_local_intersection":True,"outside_scope_links":0,"snapshot_sha256":digest,
            "candidate_sha256":sha256(candidate),"candidate_bytes":candidate.stat().st_size,
            "minimum_hitter_coverage_pct":min(r["coverage_pct"] for r in rows),"by_hitter":rows,
            "note":"Official page links only; individual clip availability is not certified."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--snapshot-dir",type=Path,default=Path("public_release_verified"))
    p.add_argument("--candidate",type=Path,default=Path("outputs/public_video_links.candidate.sqlite3"))
    p.add_argument("--local-index",type=Path,default=Path("outputs/video_links.sqlite3"))
    p.add_argument("--output",type=Path,default=Path("outputs/public_video_index.audit.json"))
    a=p.parse_args()
    result=audit(a.snapshot_dir,a.candidate,a.local_index)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in result.items() if k!="by_hitter"}|{"report":str(a.output)},indent=2))


if __name__=="__main__":
    main()
