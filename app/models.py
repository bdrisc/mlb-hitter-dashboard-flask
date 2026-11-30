"""Hitter-first MLBAM registry and Statcast schema, independent from pitcher DB."""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import CheckConstraint, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.extensions import db


class Player(db.Model):
    __tablename__ = "players"
    mlb_id: Mapped[int] = mapped_column(primary_key=True)
    player_name: Mapped[str | None] = mapped_column(db.String(140), index=True)
    name_source: Mapped[str | None] = mapped_column(db.String(30))
    bats: Mapped[str | None] = mapped_column(db.String(1))
    throws: Mapped[str | None] = mapped_column(db.String(1))


class Game(db.Model):
    __tablename__ = "games"
    game_pk: Mapped[int] = mapped_column(primary_key=True)
    game_date: Mapped[date] = mapped_column(db.Date, nullable=False, index=True)
    season: Mapped[int] = mapped_column(db.SmallInteger, nullable=False, index=True)
    game_type: Mapped[str | None] = mapped_column(db.String(2))
    home_team: Mapped[str | None] = mapped_column(db.String(5))
    away_team: Mapped[str | None] = mapped_column(db.String(5))


class Pitch(db.Model):
    __tablename__ = "pitches"
    __table_args__ = (
        UniqueConstraint("game_pk", "at_bat_number", "pitch_number", name="uq_pitches_pitch_natural_key"),
        CheckConstraint("balls BETWEEN 0 AND 3", name="valid_balls"),
        CheckConstraint("strikes BETWEEN 0 AND 2", name="valid_strikes"),
        Index("ix_pitches_batter_game_order", "batter_id", "game_pk", "at_bat_number", "pitch_number"),
        Index("ix_pitches_batter_pitcher_hand", "batter_id", "pitcher_throws", "pitch_type"),
        Index("ix_pitches_batter_count", "batter_id", "balls", "strikes"),
        Index("ix_pitches_batter_family", "batter_id", "pitch_family"),
    )
    pitch_id: Mapped[str] = mapped_column(db.String(100), primary_key=True)
    game_pk: Mapped[int] = mapped_column(ForeignKey("games.game_pk"), nullable=False)
    pitcher_id: Mapped[int] = mapped_column(ForeignKey("players.mlb_id"), nullable=False)
    batter_id: Mapped[int] = mapped_column(ForeignKey("players.mlb_id"), nullable=False)
    at_bat_number: Mapped[int] = mapped_column(nullable=False)
    pitch_number: Mapped[int] = mapped_column(nullable=False)
    inning: Mapped[int | None]
    inning_half: Mapped[str | None] = mapped_column(db.String(10))
    batter_side: Mapped[str | None] = mapped_column(db.String(1))
    pitcher_throws: Mapped[str | None] = mapped_column(db.String(1))
    balls: Mapped[int] = mapped_column(db.SmallInteger, nullable=False)
    strikes: Mapped[int] = mapped_column(db.SmallInteger, nullable=False)
    outs_when_up: Mapped[int | None] = mapped_column(db.SmallInteger)
    pitch_type: Mapped[str] = mapped_column(db.String(4), nullable=False)
    pitch_name: Mapped[str | None] = mapped_column(db.String(60))
    pitch_family: Mapped[str] = mapped_column(db.String(24), nullable=False)
    description: Mapped[str | None] = mapped_column(db.String(55))
    events: Mapped[str | None] = mapped_column(db.String(65))
    bb_type: Mapped[str | None] = mapped_column(db.String(30))
    is_swing: Mapped[bool] = mapped_column(db.Boolean, default=False, nullable=False)
    is_whiff: Mapped[bool] = mapped_column(db.Boolean, default=False, nullable=False)
    is_contact: Mapped[bool] = mapped_column(db.Boolean, default=False, nullable=False)
    is_bbe: Mapped[bool] = mapped_column(db.Boolean, default=False, nullable=False)
    release_speed: Mapped[float | None]
    release_spin_rate: Mapped[float | None]
    plate_x: Mapped[float | None]
    plate_z: Mapped[float | None]
    sz_top: Mapped[float | None]
    sz_bot: Mapped[float | None]
    zone: Mapped[int | None]
    launch_speed: Mapped[float | None]
    launch_angle: Mapped[float | None]
    hit_distance_sc: Mapped[float | None]
    hc_x: Mapped[float | None]
    hc_y: Mapped[float | None]
    launch_speed_angle: Mapped[int | None] = mapped_column(db.SmallInteger)
    estimated_ba_using_speedangle: Mapped[float | None]
    estimated_slg_using_speedangle: Mapped[float | None]
    estimated_woba_using_speedangle: Mapped[float | None]
    woba_value: Mapped[float | None]
    woba_denom: Mapped[float | None]
    delta_run_exp: Mapped[float | None]
    bat_speed: Mapped[float | None]
    swing_length: Mapped[float | None]
    attack_angle: Mapped[float | None]
    swing_path_tilt: Mapped[float | None]
    attack_direction: Mapped[float | None]
    intercept_ball_minus_batter_pos_x_inches: Mapped[float | None]
    intercept_ball_minus_batter_pos_y_inches: Mapped[float | None]
    on_1b: Mapped[int | None]
    on_2b: Mapped[int | None]
    on_3b: Mapped[int | None]
    bat_score: Mapped[int | None]
    fld_score: Mapped[int | None]


class HitterSeason(db.Model):
    """Season-level roster availability: a seed is *not* evidence of pitch coverage."""
    __tablename__ = "hitter_seasons"
    __table_args__ = (Index("ix_hitter_seasons_season_player", "season", "mlb_id"),)
    mlb_id: Mapped[int] = mapped_column(ForeignKey("players.mlb_id"), primary_key=True)
    season: Mapped[int] = mapped_column(db.SmallInteger, primary_key=True)
    source: Mapped[str] = mapped_column(db.String(60), nullable=False)


class IngestionRun(db.Model):
    __tablename__ = "ingestion_runs"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    source_file: Mapped[str] = mapped_column(db.String(500), nullable=False)
    source_sha256: Mapped[str] = mapped_column(db.String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(db.String(24), nullable=False)
    source_rows: Mapped[int] = mapped_column(default=0, nullable=False)
    accepted_rows: Mapped[int] = mapped_column(default=0, nullable=False)
    rejected_rows: Mapped[int] = mapped_column(default=0, nullable=False)
    columns_present: Mapped[str | None] = mapped_column(db.Text)
    started_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    completed_at: Mapped[datetime | None] = mapped_column(db.DateTime(timezone=True))
    error_message: Mapped[str | None] = mapped_column(db.Text)


class FanGraphsSeason(db.Model):
    """Published FG *full-season* snapshots; not computed from Statcast pitches.

    Imported only from explicit, ID-linked source files. Never attribute these
    figures to arbitrary pitch filters or to single-handedness platoon splits.
    """
    __tablename__ = 'fangraphs_season_snapshots'
    mlb_id: Mapped[int] = mapped_column(ForeignKey('players.mlb_id'), primary_key=True)
    season: Mapped[int] = mapped_column(db.SmallInteger, primary_key=True)
    values_json: Mapped[dict] = mapped_column(db.JSON, nullable=False)
    fg_player_id: Mapped[str | None] = mapped_column(db.String(30))
    source_url: Mapped[str] = mapped_column(db.String(1000), nullable=False)
    source_as_of: Mapped[date] = mapped_column(db.Date, nullable=False)
    file_sha256: Mapped[str] = mapped_column(db.String(64), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(db.DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
