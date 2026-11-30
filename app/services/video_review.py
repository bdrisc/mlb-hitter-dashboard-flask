"""Read-only hitter video review. Reuses dashboard selection and official links."""
from __future__ import annotations

import os
import sqlite3
import subprocess
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from flask import current_app, request
from sqlalchemy import select

from app.config import ROOT
from app.extensions import db
from app.models import Game, Pitch, Player, HitterSeason
from app.services.video_index import PLAY_ID, SAVANT
from app.services.phase3_analysis import _selected, bucket_key, bucket_available
from app.services.traditional_scoring import correct_rows
from app.services.contact_quality_reconciliation import contact_view
from app.services.hitter_stats import (
    SWINGING_DESCRIPTIONS, WHIFF_DESCRIPTIONS, TRACKED_DESCRIPTIONS, IN_ZONE,
    OUT_ZONE, HITS, STRIKEOUTS, WALKS, numeric,
)

PAGE_SIZE = 100
OUTCOMES = frozenset(("", "whiff", "called_strike", "hard_contact", "home_run",
                      "swing", "take", "chase", "in_zone_take", "foul",
                      "in_play", "barrel", "hit", "strikeout", "walk"))


def index_scope():
    return "local" if (current_app.config["APP_ENV"] == "development"
                       and not current_app.config.get("PUBLIC_HITTER_SNAPSHOT_DIR")
                       and "public_hitter_snapshot" not in current_app.extensions) else "public"


def index_path():
    if index_scope() == "local":
        return Path(current_app.config.get("VIDEO_INDEX_PATH") or os.getenv("VIDEO_INDEX_PATH")
                    or ROOT / "outputs" / "video_links.sqlite3").expanduser()
    return ROOT / "data" / "public_video_links.sqlite3"


def read_links(batter_id):
    try:
        with closing(sqlite3.connect(index_path().resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            meta = dict(conn.execute("SELECT key,value FROM metadata"))
            if any(meta.get(k) != v for k, v in
                   {"scope":index_scope(), "version":"1", "dashboard":"hitter", "season":"2026"}.items()):
                return None
            if index_scope() == "public":
                snapshot = current_app.extensions.get("public_hitter_snapshot")
                if not snapshot or meta.get("snapshot_sha256") != snapshot["manifest"]["files"]["hitter_demo.sqlite3"]["sha256"]:
                    return None
            return {pid: (game, pitcher, batter, play) for pid,game,pitcher,batter,play in
                    conn.execute("SELECT pitch_id,game_pk,pitcher_id,batter_id,play_id FROM links WHERE batter_id=?", (batter_id,))
                    if isinstance(play,str) and PLAY_ID.fullmatch(play)}
    except (OSError, sqlite3.Error):
        return None


def inline_enabled():
    flag = current_app.config.get("VIDEO_INLINE_ENABLED", os.getenv("VIDEO_INLINE_ENABLED", ""))
    return (index_scope() == "local" and not current_app.config.get("BEHIND_PROXY")
            and str(flag).lower() in {"1","true","yes","on"}
            and request.remote_addr in {"127.0.0.1","::1"}
            and urlsplit(request.host_url).hostname in {"localhost","127.0.0.1","::1"}
            and not any(h in request.headers for h in ("Forwarded","X-Forwarded-For","X-Forwarded-Host","X-Forwarded-Proto")))


def matching_link(row, links):
    match = links.get(row["pitch_id"])
    return match[3] if match and match[:3] == (row["game_pk"],row["pitcher_id"],row["batter_id"]) else None


def valid_ev(contact):
    value = numeric(contact.get("launch_speed")) if contact else None
    return value if value is not None and 0 < value <= 130 else None


def matches_outcome(row, outcome, contact):
    desc = (row.get("description") or "").lower()
    event = (row.get("events") or "").lower()
    eligible = row.get("pitch_type") not in (None,"","UN","IN") and desc in TRACKED_DESCRIPTIONS
    swing = eligible and desc in SWINGING_DESCRIPTIONS
    take = eligible and not swing
    ev = valid_ev(contact)
    return {
        "": True, "whiff": eligible and desc in WHIFF_DESCRIPTIONS,
        "called_strike": desc == "called_strike", "hard_contact": ev is not None and ev >= 95,
        "home_run": event == "home_run", "swing": swing, "take": take,
        "chase": swing and row.get("zone") in OUT_ZONE,
        "in_zone_take": take and row.get("zone") in IN_ZONE,
        "foul": desc in {"foul","foul_tip","foul_bunt","bunt_foul_tip"},
        "in_play": contact is not None, "barrel": contact is not None and contact.get("launch_speed_angle") == 6,
        "hit": event in HITS, "strikeout": event in STRIKEOUTS, "walk": event in WALKS,
    }[outcome]


FIELDS = ("pitch_id","game_pk","pitcher_id","batter_id","at_bat_number","pitch_number",
          "inning","inning_half","pitch_type","pitch_name","pitch_family","release_speed",
          "balls","strikes","batter_side","pitcher_throws","description","events","zone",
          "plate_x","plate_z","is_bbe","bb_type","launch_speed","launch_angle","launch_speed_angle",
          "estimated_ba_using_speedangle","estimated_woba_using_speedangle","bat_speed","swing_length","attack_angle")


def video_page(batter_id, season, filters, page, outcome=""):
    if db.session.get(HitterSeason,(batter_id,season)) is None:
        return None
    result = {"season":season,"index_ready":False,"inline_enabled":False,
              "matching_pitches":0,"linked_pitches":0,"page":page,"page_size":PAGE_SIZE,"pitches":[]}
    if season != 2026:
        return dict(result, status="season_not_supported")
    links = read_links(batter_id)
    query = (select(*[getattr(Pitch,f) for f in FIELDS], Game.game_date, Game.home_team,
                    Game.away_team, Player.player_name.label("pitcher_name"))
             .join(Game,Game.game_pk==Pitch.game_pk)
             .outerjoin(Player,Player.mlb_id==Pitch.pitcher_id)
             .where(Pitch.batter_id==batter_id,Game.season==season)
             .order_by(Game.game_date,Pitch.game_pk,Pitch.at_bat_number,Pitch.pitch_number))
    rows = correct_rows([dict(r) for r in db.session.execute(query).mappings()],season)
    base = [r for r in rows if _selected(r,filters)]
    if not bucket_available(rows,base,filters):
        raise ValueError("Unknown or unavailable pitch group")
    matched = []
    for row in base:
        if filters["bucket"] is not None and bucket_key(row,filters["group_by"]) != filters["bucket"]:
            continue
        contact = contact_view(row,season)
        if not matches_outcome(row,outcome,contact):
            continue
        result["matching_pitches"] += 1
        play = matching_link(row,links or {})
        if not play:
            continue
        la = numeric(contact.get("launch_angle")) if contact else None
        matched.append({
            "pitch_id":row["pitch_id"],"game_date":row["game_date"].isoformat(),
            "inning":row["inning"],"pitch_type":row["pitch_name"] or row["pitch_type"],
            "pitch_type_code":row["pitch_type"],"velocity":numeric(row["release_speed"]),
            "count":f'{row["balls"]}-{row["strikes"]}',"batter_side":row["batter_side"],
            "pitcher_hand":row["pitcher_throws"],"pitcher_name":row["pitcher_name"],
            "pitcher_id":row["pitcher_id"],"description":row["description"],"events":row["events"],
            "plate_x":numeric(row["plate_x"]),"plate_z":numeric(row["plate_z"]),
            "exit_velocity":valid_ev(contact),"launch_angle":la if la is not None and -90<=la<=90 else None,
            "bat_speed":numeric(row["bat_speed"]),"swing_length":numeric(row["swing_length"]),
            "attack_angle":numeric(row["attack_angle"]),
            "xba":numeric(row["estimated_ba_using_speedangle"]),
            "xwoba":numeric(row["estimated_woba_using_speedangle"]),
            "video_url":SAVANT+play,
        })
    start=(page-1)*PAGE_SIZE
    return dict(result,index_ready=links is not None,inline_enabled=inline_enabled(),
                linked_pitches=len(matched),pitches=matched[start:start+PAGE_SIZE],
                status="ok" if links is not None else "index_unavailable")


def clip_for_pitch(batter_id,pitch_id):
    if not inline_enabled() or request.headers.get("X-Video-Review") != "1":
        return None
    if db.session.get(HitterSeason,(batter_id,2026)) is None:
        return None
    row=db.session.execute(select(Pitch.pitch_id,Pitch.game_pk,Pitch.pitcher_id,Pitch.batter_id)
        .join(Game,Game.game_pk==Pitch.game_pk)
        .where(Pitch.pitch_id==pitch_id,Pitch.batter_id==batter_id,Game.season==2026)).mappings().one_or_none()
    play=matching_link(row,read_links(batter_id) or {}) if row else None
    return resolve_clip(play) if play else None


class _ClipParser(HTMLParser):
    def __init__(self, play_id):
        super().__init__()
        self.play_id = play_id
        self.inside = False
        self.url = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "video":
            self.inside = (
                attrs.get("id") == "sporty"
                and (attrs.get("classid") or "").lower() == self.play_id.lower()
            )
        elif tag == "source" and self.inside:
            value = attrs.get("src") or ""
            try:
                parsed = urlsplit(value)
                if (
                    parsed.scheme == "https"
                    and parsed.netloc == "sporty-clips.mlb.com"
                    and parsed.path.lower().endswith(".mp4")
                ):
                    self.url = value
            except ValueError:
                pass

    def handle_endtag(self, tag):
        if tag == "video":
            self.inside = False


def extract_clip(html: str, play_id: str) -> str | None:
    if not PLAY_ID.fullmatch(play_id):
        return None
    parser = _ClipParser(play_id)
    parser.feed(html)
    return parser.url


def resolve_clip(play_id: str) -> str | None:
    """Use the existing Node request method for one authorized local page."""
    if not PLAY_ID.fullmatch(play_id) or not inline_enabled():
        return None
    try:
        result = subprocess.run(
            ["node", str(ROOT / "scripts" / "fetch_video_page.mjs"), play_id],
            capture_output=True,
            timeout=12,
            check=False,
        )
        if result.returncode or len(result.stdout) > 256_000:
            return None
        return extract_clip(result.stdout.decode("utf-8", errors="replace"), play_id)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
