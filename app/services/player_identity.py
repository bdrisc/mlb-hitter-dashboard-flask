"""Optional authoritative hitter identity enrichment via MLB Stats API.

Never infer the hitter's full name from Savant's pitcher-only `player_name`.
Fetches happen only when a user explicitly runs the administrative CLI.
"""
from __future__ import annotations

import json
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlalchemy import or_, select

from app.extensions import db
from app.models import HitterSeason, Player

BASE = "https://statsapi.mlb.com/api/v1/people"


def fetch_people(ids: list[int]) -> dict[int, dict]:
    if not ids:
        return {}
    params = urlencode({"personIds": ",".join(map(str, ids))})
    req = Request(f"{BASE}?{params}", headers={"User-Agent": "MLB-Hitter-Dashboard/1.0"})
    with urlopen(req, timeout=35) as response:
        data = json.load(response)
    people = data.get("people")
    if not isinstance(people, list):
        raise ValueError("Unexpected Stats API player response format")
    return {int(p["id"]): p for p in people if isinstance(p, dict) and p.get("id")}


def enrich_registry(*, batch_size: int = 50, only_missing: bool = True, throttle: float = .35) -> dict:
    q = select(Player).join(HitterSeason, HitterSeason.mlb_id == Player.mlb_id).distinct()
    if only_missing:
        q = q.where(or_(Player.player_name.is_(None), Player.bats.is_(None), Player.throws.is_(None)))
    hitters = list(db.session.scalars(q.order_by(Player.mlb_id)))
    resolved = 0
    failures = []
    for offset in range(0, len(hitters), batch_size):
        current = hitters[offset:offset + batch_size]
        ids = [p.mlb_id for p in current]
        try:
            response = fetch_people(ids)
        except Exception as exc:
            failures.append({"ids": ids, "reason": str(exc)})
            continue
        for player in current:
            payload = response.get(player.mlb_id)
            if not payload:
                failures.append({"ids": [player.mlb_id], "reason": "Missing from API response"})
                continue
            name = payload.get("fullName")
            if isinstance(name, str) and name.strip():
                player.player_name = name.strip()
                player.name_source = "mlb_stats_api"
            bats = (payload.get("batSide") or {}).get("code")
            throws = (payload.get("pitchHand") or {}).get("code")
            if bats in {"R", "L", "S"}:
                player.bats = bats
            if throws in {"R", "L"}:
                player.throws = throws
            resolved += 1
        db.session.commit()
        if throttle and offset + batch_size < len(hitters):
            time.sleep(throttle)
    return {"requested_players": len(hitters), "updated_players": resolved,
            "failed_batches_or_ids": failures, "complete": not failures,
            "note": "MLBAM IDs are immutable and batting handedness supports switch hitters (S)."}
