"""Hitter video sidecar contract, independent of the pitcher database."""
import re

PLAY_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
SAVANT = "https://baseballsavant.mlb.com/sporty-videos?playId="
SCHEMA = """
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE links (
    pitch_id TEXT PRIMARY KEY, game_pk INTEGER NOT NULL,
    pitcher_id INTEGER NOT NULL, batter_id INTEGER NOT NULL,
    play_id TEXT NOT NULL UNIQUE
);
CREATE INDEX links_batter ON links(batter_id);
"""


def official_play_id(url: str) -> str:
    if not url.startswith(SAVANT):
        raise ValueError("Noncanonical official video link")
    value = url[len(SAVANT):]
    if not PLAY_ID.fullmatch(value):
        raise ValueError("Invalid play ID")
    return value.lower()
