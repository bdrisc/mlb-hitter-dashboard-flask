"""Hitter-centered SQL queries and explicit data-quality metadata."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import String, case, cast, func, select
from app.extensions import db
from app.models import Game, HitterSeason, IngestionRun, Pitch, Player
from app.services.pitch_families import PITCH_FAMILY_ORDER, family_mapping
from app.services.source_audit import EXPECTED_GAMES, HITTER_FEATURES, REFERENCE_PITCH_ROWS


def registry(season: int | None, search: str = "", limit: int = 1500) -> list[dict]:
    """Only actual hitters from seeds or ingested data; pitchers not mistaken as hitters."""
    conditions = []
    if season is not None:
        conditions.append(HitterSeason.season == season)
    if search.strip():
        needle = search.strip()
        conditions.append((Player.player_name.ilike(f"%{needle}%")) | (cast(Player.mlb_id, String).like(f"%{needle}%")))
    query = (select(Player.mlb_id, Player.player_name, Player.bats, Player.throws,
                    HitterSeason.season, HitterSeason.source)
             .join(HitterSeason, Player.mlb_id == HitterSeason.mlb_id)
             .where(*conditions)
             .order_by(Player.player_name, Player.mlb_id, HitterSeason.season)
             .limit(limit))
    rows = db.session.execute(query).all()
    indexed = {}
    for pid, name, bats, throws, year, source in rows:
        player = indexed.setdefault(pid, {"mlbam_id": pid, "name": name or f"MLB ID {pid}",
                                          "name_resolved": bool(name), "bats": bats, "throws": throws,
                                          "seasons": [], "registry_sources": []})
        player["seasons"].append(year)
        if source not in player["registry_sources"]:
            player["registry_sources"].append(source)
    return list(indexed.values())


def season_options() -> list[int]:
    return list(db.session.scalars(select(HitterSeason.season).distinct().order_by(HitterSeason.season.desc())))


def profile(mlbam_id: int, season: int | None = None) -> dict | None:
    player = db.session.get(Player, mlbam_id)
    has_season = db.session.scalar(select(func.count()).select_from(HitterSeason).where(HitterSeason.mlb_id == mlbam_id))
    if not player or not has_season:
        return None
    # Group/count in SQL; never load a season of pitches into the web process.
    conditions = [Pitch.batter_id == mlbam_id]
    if season is not None:
        conditions.append(Game.season == season)
    aggregate = db.session.execute(select(
        func.count(Pitch.pitch_id), func.count(func.distinct(Game.game_pk)),
        func.min(Game.game_date), func.max(Game.game_date),
        func.sum(case((Pitch.is_bbe.is_(True), 1), else_=0)),
        func.count(Pitch.launch_speed), func.count(Pitch.launch_angle),
        func.count(Pitch.hc_x), func.count(Pitch.hc_y),
        func.count(Pitch.bat_speed), func.count(Pitch.estimated_woba_using_speedangle),
    ).join(Game, Game.game_pk == Pitch.game_pk).where(*conditions)).one()
    total = aggregate[0]
    groups = db.session.execute(select(Pitch.pitch_family, func.count(Pitch.pitch_id))
        .join(Game, Game.game_pk == Pitch.game_pk).where(*conditions)
        .group_by(Pitch.pitch_family)).all()
    counts = {f: 0 for f in PITCH_FAMILY_ORDER}
    counts.update({k: int(v) for k, v in groups})
    return {
        "hitter": {"mlbam_id": mlbam_id, "name": player.player_name or f"MLB ID {mlbam_id}",
                   "name_resolved": bool(player.player_name), "bats": player.bats, "throws": player.throws},
        "season": season, "has_statcast_pitches": total > 0,
        "pitch_count": total, "games": aggregate[1],
        "date_from": aggregate[2].isoformat() if aggregate[2] else None,
        "date_to": aggregate[3].isoformat() if aggregate[3] else None,
        "batted_ball_events": int(aggregate[4] or 0),
        "field_coverage": {
            field: {"non_null": int(n or 0), "pct_of_pitches": round(100 * n / total, 2) if total else None}
            for field, n in zip(["launch_speed", "launch_angle", "hc_x", "hc_y", "bat_speed", "estimated_woba_using_speedangle"], aggregate[5:])
        },
        "pitch_families": [{"family": fam, "pitches": counts[fam],
                            "share_pct": round(100 * counts[fam] / total, 2) if total else None}
                           for fam in PITCH_FAMILY_ORDER],
        "pitch_family_definitions": family_mapping(),
        "scope_note": "Phase 1 inventory and coverage only; no computed batting metrics are published yet.",
    }


def coverage() -> dict:
    rows = db.session.execute(select(
        Game.season, func.count(Pitch.pitch_id), func.count(func.distinct(Game.game_pk)),
        func.count(func.distinct(Pitch.batter_id)),
        func.min(Game.game_date), func.max(Game.game_date),
        func.count(Pitch.launch_speed), func.count(Pitch.launch_angle),
        func.count(Pitch.hc_x), func.count(Pitch.hc_y), func.count(Pitch.bat_speed),
        func.count(Pitch.estimated_woba_using_speedangle),
    ).select_from(Pitch).join(Game, Game.game_pk == Pitch.game_pk).group_by(Game.season)).all()
    result = {}
    for row in rows:
        (year, n, games, hitters, first, last, ev, la, x, y, bat, xwoba) = row
        expected = EXPECTED_GAMES.get(year)
        result[str(year)] = {
            "pitches": n, "games": games, "hitters_with_pitches": hitters,
            "expected_games": expected,
            "game_count_matches_reference": games == expected if expected else None,
            "reference_pitch_count_not_exact_target": REFERENCE_PITCH_ROWS.get(year),
            "first_date": first.isoformat() if first else None,
            "last_date": last.isoformat() if last else None,
            "field_non_null": {"launch_speed": ev, "launch_angle": la,
                               "hc_x": x, "hc_y": y, "bat_speed": bat,
                               "estimated_woba_using_speedangle": xwoba},
            "certified_complete": False,
            "reason": "Game/pitch counts and full-field integrity have not been certified.",
        }
    registry_counts = db.session.execute(select(HitterSeason.season,
        func.count(func.distinct(HitterSeason.mlb_id))).group_by(HitterSeason.season)).all()
    last = db.session.scalar(select(func.max(IngestionRun.completed_at)).where(IngestionRun.status == "succeeded"))
    return {"seasons": result,
            "registry_hitters_by_season": {str(yr): n for yr, n in registry_counts},
            "last_ingested_at": last.isoformat() if last else None,
            "pitch_count": sum(y["pitches"] for y in result.values()),
            "status": "source_audit_pending" if result else "no_statcast_ingested",
            "note": "A seeded hitter registry is not evidence that those hitters have full-season Statcast records."}
