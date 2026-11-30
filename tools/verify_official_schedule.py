"""Read-only official MLB schedule audit for completed 2025 and 2026 seasons.

Usage from hitter dashboard repository root:
    python -m tools.verify_official_schedule --offline --output official_schedule_audit_v2.json

Requires cached 2025/2026 schedule JSON from v1 (or omit --offline to fetch fresh).
Does NOT validate individual pitch identities, events or Statcast measurements.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://statsapi.mlb.com/api/v1/schedule"


def fetch_schedule(year: int, cache_dir: Path, offline: bool) -> tuple[dict, dict]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"official_mlb_schedule_{year}.json"
    url = BASE_URL + "?" + urlencode({"sportId": 1, "season": year, "gameTypes": "R"})
    if offline:
        if not cache_path.is_file():
            raise FileNotFoundError(f"Schedule cache not found: {cache_path}")
        raw = cache_path.read_bytes()
        origin = "cached"
    else:
        failures = []
        for attempt in range(3):
            try:
                req = Request(url, headers={
                    "User-Agent": "HitterDashboard-Schedule-Audit/2.0 (research validation)",
                    "Accept": "application/json",
                })
                with urlopen(req, timeout=35) as r:
                    raw = r.read()
                break
            except (HTTPError, URLError, TimeoutError, OSError) as exc:
                failures.append(f"{type(exc).__name__}: {exc}")
                if attempt < 2:
                    time.sleep(attempt + 1)
        else:
            raise RuntimeError(f"MLB schedule unavailable for {year}: {'; '.join(failures)}")
        cache_path.write_bytes(raw)
        origin = "fresh_fetch"
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("dates"), list):
        raise ValueError(f"Unexpected MLB schedule payload for {year}")
    metadata = {
        "year": year,
        "source_url": url,
        "source_type": origin,
        "cache_file": str(cache_path),
        "json_sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": len(raw),
    }
    return payload, metadata


def _team_name(game: dict, side: str) -> str | None:
    try:
        return game["teams"][side]["team"]["name"]
    except (KeyError, TypeError):
        return None


def _is_canceled(status: dict) -> bool:
    # MLB can surface a canceled game with a misleading abstract 'Final'.
    # Detailed state/reason has precedence over abstract or coded Final.
    descriptors = (
        status.get("detailedState"),
        status.get("reason"),
        status.get("abstractGameState"),
    )
    return any("cancel" in str(value).lower() for value in descriptors if value)


def extract_games(payload: dict) -> dict:
    grouped: dict[int, list[dict]] = defaultdict(list)
    errors: list[dict] = []
    total_regular_rows = 0
    for date_entry in payload.get("dates", []):
        if not isinstance(date_entry, dict) or not isinstance(date_entry.get("games", []), list):
            errors.append({"reason": "malformed_date_entry"})
            continue
        schedule_date = date_entry.get("date")
        for game in date_entry.get("games", []):
            if not isinstance(game, dict):
                errors.append({"reason": "malformed_game_entry"})
                continue
            if game.get("gameType") != "R":
                continue
            total_regular_rows += 1
            try:
                gid = int(game["gamePk"])
            except (KeyError, TypeError, ValueError):
                errors.append({"reason": "invalid_gamePk", "entry": str(game)[:180]})
                continue
            status = game.get("status") or {}
            if not isinstance(status, dict):
                errors.append({"reason": "invalid_status", "game_pk": gid})
                continue
            canceled = _is_canceled(status)
            is_final = (
                status.get("abstractGameState") == "Final"
                or status.get("codedGameState") == "F"
            ) and not canceled
            grouped[gid].append({
                "game_pk": gid,
                "official_date": game.get("officialDate"),
                "schedule_date": schedule_date,
                "status": status.get("detailedState"),
                "reason": status.get("reason"),
                "abstract_state": status.get("abstractGameState"),
                "coded_state": status.get("codedGameState"),
                "canceled": canceled,
                "final_played": is_final,
                "away": _team_name(game, "away"),
                "home": _team_name(game, "home"),
            })

    played: dict[int, dict] = {}
    canceled_games: dict[int, dict] = {}
    nonfinal: dict[int, dict] = {}
    duplicate_samples: list[dict] = []
    duplicate_count = 0
    for gid, records in grouped.items():
        if len(records) > 1:
            duplicate_count += len(records) - 1
            if len(duplicate_samples) < 12:
                duplicate_samples.append({
                    "game_pk": gid,
                    "repeated_rows": len(records),
                    "dates": sorted({str(r["official_date"]) for r in records}),
                    "statuses": sorted({str(r["status"]) for r in records}),
                })
        dates = {r["official_date"] for r in records if r["official_date"]}
        if len(dates) > 1:
            errors.append({"reason": "conflicting_official_dates", "game_pk": gid, "dates": sorted(dates)})
        categories = {"canceled" if r["canceled"] else "played" if r["final_played"] else "other" for r in records}
        if "canceled" in categories and "played" in categories:
            errors.append({"reason": "conflicting_canceled_vs_final_status", "game_pk": gid})
        # Use one canonical record; ignore repeated identical entries. A genuinely
        # conflicting duplicate is kept in errors, and must block certification.
        if "played" in categories:
            played[gid] = next(r for r in records if r["final_played"])
        elif "canceled" in categories:
            canceled_games[gid] = next(r for r in records if r["canceled"])
        else:
            nonfinal[gid] = records[0]
    return {
        "played": played,
        "canceled": canceled_games,
        "nonfinal": nonfinal,
        "errors": errors,
        "duplicate_count": duplicate_count,
        "duplicate_samples": duplicate_samples,
        "total_regular_schedule_rows": total_regular_rows,
        "unique_regular_schedule_ids": len(grouped),
    }


def compare_year(year: int, local: dict[int, str], payload: dict) -> dict:
    official = extract_games(payload)
    playable = official["played"]
    official_ids = set(playable)
    local_ids = set(local)
    missing = sorted(official_ids - local_ids)
    extraneous = sorted(local_ids - official_ids)
    mismatched_dates: list[dict] = []
    no_official_date: list[int] = []
    for gid in sorted(local_ids & official_ids):
        off = playable[gid]["official_date"]
        if not off:
            no_official_date.append(gid)
        elif str(off)[:10] != local[gid]:
            mismatched_dates.append({"game_pk": gid, "database_date": local[gid], "official_date": off})
    checks = {
        "played_game_id_set_exact_match": not missing and not extraneous,
        "official_date_match_for_every_played_game": not mismatched_dates and not no_official_date,
        "no_malformed_or_conflicting_schedule_entries": not official["errors"],
    }
    return {
        "year": year,
        "database_games": len(local_ids),
        "official_final_played_games": len(official_ids),
        "official_canceled_games_excluded": len(official["canceled"]),
        "official_nonfinal_games_excluded": len(official["nonfinal"]),
        "official_canceled_game_examples": list(official["canceled"].values())[:20],
        "game_823490_official_disposition": (
            official["canceled"].get(823490)
            or official["played"].get(823490)
            or official["nonfinal"].get(823490)
        ) if year == 2026 else None,
        "schedule_rows": official["total_regular_schedule_rows"],
        "unique_schedule_game_ids": official["unique_regular_schedule_ids"],
        "benign_duplicate_schedule_rows": official["duplicate_count"],
        "duplicate_samples": official["duplicate_samples"],
        "checks": checks,
        "all_checks_pass": all(checks.values()),
        "official_played_games_missing_in_database": {"count": len(missing), "sample": missing[:30]},
        "database_games_not_official_played": {"count": len(extraneous), "sample": extraneous[:30]},
        "game_official_date_mismatches": {"count": len(mismatched_dates), "sample": mismatched_dates[:30]},
        "game_official_date_unavailable": {"count": len(no_official_date), "sample": no_official_date[:30]},
        "schedule_errors": {"count": len(official["errors"]), "sample": official["errors"][:30]},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("official_schedule_audit_v2.json"))
    parser.add_argument("--cache-dir", type=Path, default=Path("certification/official_schedule"))
    parser.add_argument("--offline", action="store_true", help="Reuse MLB JSON downloaded in earlier audit")
    args = parser.parse_args()

    from app import create_app
    from app.extensions import db
    from app.models import Game
    from sqlalchemy import select

    app = create_app()
    local_seasons: dict[int, dict[int, str]] = {}
    with app.app_context():
        for year in (2025, 2026):
            rows = db.session.execute(select(Game.game_pk, Game.game_date).where(Game.season == year)).all()
            local_seasons[year] = {int(gid): dt.isoformat() for gid, dt in rows}

    report = {
        "audit_version": "official_mlb_schedule_played_game_id_date_v2",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "interpretation": (
            "Independent game identity/date parity against official MLB regular-season "
            "played final games; cancelations excluded, same-game schedule duplicates "
            "deduplicated and conflict-checked. This does NOT certify pitch/event identity, "
            "scoring, or full Statcast tracking."
        ),
        "sources": {}, "seasons": {}, "all_seasons_pass": False,
    }
    for year in (2025, 2026):
        try:
            payload, meta = fetch_schedule(year, args.cache_dir, args.offline)
            report["sources"][str(year)] = meta
            report["seasons"][str(year)] = compare_year(year, local_seasons[year], payload)
        except (OSError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            report["seasons"][str(year)] = {"all_checks_pass": False, "error": f"{type(exc).__name__}: {exc}"}
    report["all_seasons_pass"] = all(
        report["seasons"].get(str(y), {}).get("all_checks_pass") is True for y in (2025, 2026)
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({
        "seasons": report["seasons"],
        "all_seasons_pass": report["all_seasons_pass"],
        "saved_report": str(args.output),
        "schedule_cache": str(args.cache_dir),
    }, indent=2))
    print("FINAL STATUS: " + ("OFFICIAL PLAYED-GAME SCHEDULE PARITY PASS" if report["all_seasons_pass"]
                                else "OFFICIAL SCHEDULE PARITY INCOMPLETE / REVIEW REQUIRED"))
    if not report["all_seasons_pass"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
