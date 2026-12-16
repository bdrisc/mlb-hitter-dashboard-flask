"""Phase 1 API: directory, season, registry, and honest data quality."""
from __future__ import annotations

from flask import Blueprint, current_app, jsonify, request
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.extensions import db
from app.services.hitter_queries import coverage, profile, registry, season_options

api = Blueprint("api", __name__)


def _season_arg() -> int | None:
    value = request.args.get("season", "").strip()
    if not value:
        return None
    try:
        year = int(value)
    except ValueError as exc:
        raise ValueError("season must be an integer") from exc
    if not 2015 <= year <= 2100:
        raise ValueError("season must be between 2015 and 2100")
    return year


@api.errorhandler(ValueError)
def invalid(error):
    return jsonify(error="validation_error", message=str(error)), 400


@api.get("/health")
@api.get("/live")
def health():
    return jsonify(status="ok", app="mlb-hitter-dashboard", version=current_app.config["APP_VERSION"])


@api.get("/ready")
def ready():
    try:
        db.session.execute(text("SELECT 1"))
        return jsonify(status="ready", database="ok")
    except SQLAlchemyError:
        db.session.rollback()
        return jsonify(status="unavailable", database="unavailable"), 503


@api.get("/seasons")
def seasons():
    return jsonify(seasons=season_options())


@api.get("/hitters")
def hitters():
    year = _season_arg()
    q = request.args.get("q", "")
    if len(q) > 100:
        raise ValueError("q is too long")
    try:
        limit = int(request.args.get("limit", "1000"))
    except ValueError as exc:
        raise ValueError("limit must be an integer") from exc
    if not 1 <= limit <= 3000:
        raise ValueError("limit must be between 1 and 3000")
    records = registry(year, q, limit)
    return jsonify(hitters=records, count=len(records),
                   query={"season": year, "q": q, "limit": limit},
                   note="Registry presence does not mean full-season Statcast coverage.")


@api.get("/hitters/<int:mlbam_id>/profile")
def hitter_profile(mlbam_id: int):
    year = _season_arg()
    result = profile(mlbam_id, year)
    if result is None:
        return jsonify(error="hitter_not_found", mlbam_id=mlbam_id), 404
    return jsonify(result)


@api.get("/coverage")
def data_coverage():
    return jsonify(coverage())


@api.get("/hitters/<int:mlbam_id>/stats")
def hitter_stats(mlbam_id: int):
    """Phase 2: audited per-season metrics, including platoon and published scope."""
    year=_season_arg()
    if year is None or year not in (2025,2026):
        raise ValueError("A single audited season (2025 or 2026) is required for statistical profiles")
    hand=request.args.get('pitcher_hand', '').strip().upper() or None
    if hand not in (None,'L','R'):
        raise ValueError('pitcher_hand must be L or R')
    from app.services.phase2_queries import get_stats
    result=get_stats(mlbam_id,year,hand)
    if result is None:
        return jsonify(error='hitter_season_not_found',mlbam_id=mlbam_id,season=year),404
    return jsonify(result)


@api.get('/hitters/<int:mlbam_id>/analysis')
def hitter_phase3_analysis(mlbam_id: int):
    """Phase 3: filtered metrics plus comparable Pitch Family/Type/Velocity rows."""
    year=_season_arg()
    if year is None:
        raise ValueError('A single 2025 or 2026 season is required')
    from app.services.phase3_analysis import validate_filters
    from app.services.phase2_queries import get_phase3_analysis
    params=validate_filters(
        season=year,
        pitcher_hand=request.args.get('pitcher_hand'),
        batter_side=request.args.get('batter_side'),
        count=request.args.get('count'),count_group=request.args.get('count_group'),zones=request.args.get('zones'),
        date_from=request.args.get('date_from'),
        date_to=request.args.get('date_to'),
        group_by=request.args.get('group_by','families'),
        bucket=request.args.get('bucket'),
        team=request.args.get('team'),
        opponent=request.args.get('opponent'),
        home_away=request.args.get('home_away'),
    )
    result=get_phase3_analysis(mlbam_id,year,params)
    if result is None:
        return jsonify(error='hitter_season_not_found',mlbam_id=mlbam_id,season=year),404
    from app.services.phase7_scores import season_scores
    result['phase7_scores']=season_scores(mlbam_id,year)
    return jsonify(result)

@api.get('/hitters/<int:mlbam_id>/visuals')
def hitter_phase4_visuals(mlbam_id: int):
    """Phase 4 charts; the same Phase 3 pitch-level filter contract."""
    year=_season_arg()
    if year is None:
        raise ValueError('A single 2025 or 2026 season is required')
    from app.services.phase3_analysis import validate_filters
    from app.services.phase4_queries import get_phase4_visuals
    params=validate_filters(
        season=year,
        pitcher_hand=request.args.get('pitcher_hand'),
        batter_side=request.args.get('batter_side'),
        count=request.args.get('count'),count_group=request.args.get('count_group'),zones=request.args.get('zones'),
        date_from=request.args.get('date_from'),
        date_to=request.args.get('date_to'),
        group_by=request.args.get('group_by','families'),
        bucket=request.args.get('bucket'),
        team=request.args.get('team'),
        opponent=request.args.get('opponent'),
        home_away=request.args.get('home_away'),
    )
    result=get_phase4_visuals(mlbam_id,year,params)
    if result is None:
        return jsonify(error='hitter_season_not_found',mlbam_id=mlbam_id,season=year),404
    return jsonify(result)


@api.get('/hitters/<int:mlbam_id>/swing-mechanics')
def hitter_phase5_swing_mechanics(mlbam_id: int):
    """Filtered bat-tracking, plus separately scoped season/side Swing+ profiles."""
    year=_season_arg()
    if year not in (2025,2026):
        raise ValueError('Phase 5 requires season 2025 or 2026')
    from app.services.phase3_analysis import validate_filters
    from app.services.phase5_queries import get_phase5_mechanics
    params=validate_filters(
        season=year,pitcher_hand=request.args.get('pitcher_hand'),
        batter_side=request.args.get('batter_side'),count=request.args.get('count'),count_group=request.args.get('count_group'),zones=request.args.get('zones'),
        date_from=request.args.get('date_from'),date_to=request.args.get('date_to'),
        group_by=request.args.get('group_by','families'),bucket=request.args.get('bucket'),
        team=request.args.get('team'),opponent=request.args.get('opponent'),
        home_away=request.args.get('home_away'),
    )
    result=get_phase5_mechanics(mlbam_id,year,params)
    if result is None:
        return jsonify(error='hitter_season_not_found',mlbam_id=mlbam_id,season=year),404
    return jsonify(result)


@api.post('/hitters/<int:mlbam_id>/swing-sensitivity')
def hitter_phase5_sensitivity(mlbam_id: int):
    """Explicit hypothetical full-fit response, never a causal effect estimate."""
    from app.services.swing_mechanics import simulate
    from app.models import Player, HitterSeason
    payload=request.get_json(silent=True)
    if not isinstance(payload,dict):raise ValueError('Expected JSON object')
    if set(payload)-{'season','side','changes'}:
        raise ValueError('Unexpected scenario parameters')
    try:season=int(payload.get('season'))
    except (TypeError,ValueError) as exc:raise ValueError('Valid season required') from exc
    if season not in (2025,2026):raise ValueError('Only 2025/2026 supported')
    if db.session.get(Player,mlbam_id) is None or db.session.get(HitterSeason,(mlbam_id,season)) is None:
        return jsonify(error='hitter_season_not_found',mlbam_id=mlbam_id,season=season),404
    return jsonify(simulate(mlbam_id,season,payload.get('side'),payload.get('changes')))

@api.get('/hitters/<int:mlbam_id>/decision-quality')
def hitter_phase7_discipline(mlbam_id: int):
    """Observed zone/chase plus an explicitly non-Respected+ empirical comparator.

    No unverified Decision+ or Respected+ values are exposed on this route.
    """
    year = _season_arg()
    if year not in (2025, 2026):
        raise ValueError('Phase 7 only supports audited 2025 and 2026 hitter data')
    from app.services.phase3_analysis import validate_filters
    from app.services.phase7_queries import get_phase7_discipline
    params=validate_filters(
        season=year,pitcher_hand=request.args.get('pitcher_hand'),
        batter_side=request.args.get('batter_side'),count=request.args.get('count'),count_group=request.args.get('count_group'),zones=request.args.get('zones'),
        date_from=request.args.get('date_from'),date_to=request.args.get('date_to'),
        group_by=request.args.get('group_by','families'),bucket=request.args.get('bucket'),
        team=request.args.get('team'),opponent=request.args.get('opponent'),
        home_away=request.args.get('home_away'))
    result=get_phase7_discipline(mlbam_id,year,params)
    if result is None:
        return jsonify(error='hitter_season_not_found',mlbam_id=mlbam_id,season=year),404
    return jsonify(result)

# Hitter Video Review (additive endpoints only).
from app.blueprints.video_api import register_video_routes
register_video_routes(api)


@api.get("/hitters/<int:mlbam_id>/evaluation-overview")
def hitter_evaluation_overview(mlbam_id):
    year = _season_arg()
    if year not in (2025, 2026):
        raise ValueError("Select one supported season")
    from app.services.evaluation_overview import build_overview
    result = build_overview(mlbam_id, year)
    if result is None:
        return jsonify(error="hitter_season_not_found"), 404
    return jsonify(result)
