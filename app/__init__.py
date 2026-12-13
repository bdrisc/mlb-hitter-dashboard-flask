"""MLB Hitter Dashboard Flask application factory."""
from __future__ import annotations

import os

from flask import Flask, jsonify, request
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import Config
from app.extensions import db, migrate
from app.hub_framing import allow_hub_frame


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config["PUBLIC_HITTER_SNAPSHOT_DIR"] = os.getenv("PUBLIC_HITTER_SNAPSHOT_DIR", "")
    app.config["HUB_PUBLIC_FRAME_ORIGIN"] = os.getenv("HUB_PUBLIC_FRAME_ORIGIN", "")
    if test_config:
        app.config.update(test_config)
    public_dir = app.config.get("PUBLIC_HITTER_SNAPSHOT_DIR")
    if public_dir:
        from app.services.public_snapshot import load_snapshot, read_only_url
        snapshot = load_snapshot(public_dir)
        if app.config["APP_ENV"] == "production":
            from app.services.public_snapshot import require_parity_seal
            require_parity_seal(snapshot["directory"])
        app.extensions["public_hitter_snapshot"] = snapshot
        app.config["SQLALCHEMY_DATABASE_URI"] = read_only_url(snapshot["directory"] / "hitter_demo.sqlite3")
    if app.config["APP_ENV"] == "production":
        if app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite") and not public_dir:
            raise RuntimeError("Production must use dedicated PostgreSQL or an explicitly verified read-only public snapshot.")
        if app.config["SECRET_KEY"] == "development-only":
            raise RuntimeError("Configure SECRET_KEY for production.")
        app.config.update(SESSION_COOKIE_SECURE=True, PREFERRED_URL_SCHEME="https")
    if app.config["BEHIND_PROXY"]:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.json.sort_keys = False
    db.init_app(app)
    migrate.init_app(app, db)
    from app import models  # noqa: F401
    from app.blueprints.api import api
    from app.blueprints.main import main
    from app.commands.hitter import hitter_cli
    app.register_blueprint(main)
    app.register_blueprint(api, url_prefix="/api/v1")
    # The timing feature is available only for the sealed public cohort.
    snapshot = app.extensions.get("public_hitter_snapshot")
    has_timing = bool(snapshot and (snapshot["directory"] / "swing_timing_manifest.json").is_file())
    require_timing = bool(snapshot and len(snapshot["manifest"]["cohort"]) == 100 and app.config["APP_ENV"] == "production")
    app.config["PUBLIC_SWING_TIMING_ENABLED"] = has_timing or require_timing
    if app.config["PUBLIC_SWING_TIMING_ENABLED"]:
        from app.blueprints.public_swing_timing import bp as public_timing, load_support
        app.extensions["public_swing_timing"] = load_support(
            app.extensions["public_hitter_snapshot"],
            require_seal=app.config["APP_ENV"] == "production",
        )
        app.register_blueprint(public_timing)

    app.cli.add_command(hitter_cli)

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        if request.path == "/contact-explorer/" or (request.path == "/projection-lab/" and request.args.get("compact") == "1"):
            # Allow only same-origin embedding of the Explorer or compact projection.
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
            response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        else:
            response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        allow_hub_frame(app, request, response)
        return response

    @app.errorhandler(404)
    def not_found(_):
        return jsonify(error="not_found"), 404

    return app
