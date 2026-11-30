"""Environment-backed config; always separate from the pitcher database."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = ROOT / "instance"
INSTANCE.mkdir(exist_ok=True)


def database_url() -> str:
    url = os.getenv("DATABASE_URL", f"sqlite:///{(INSTANCE / 'hitter_dashboard.sqlite3').as_posix()}")
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


class Config:
    APP_ENV = os.getenv("APP_ENV", "development").lower()
    APP_VERSION = os.getenv("APP_VERSION", "phase-1")
    SECRET_KEY = os.getenv("SECRET_KEY", "development-only")
    SQLALCHEMY_DATABASE_URI = database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    BEHIND_PROXY = os.getenv("BEHIND_PROXY", "false").lower() in {"1", "true", "yes"}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    JSON_SORT_KEYS = False
