"""Video routes registered on the existing API blueprint."""
from flask import jsonify, request
from app.services import video_review
from app.services.phase3_analysis import validate_filters


def videos(mlbam_id):
    from app.blueprints.api import _season_arg
    year=_season_arg()
    if year not in (2025,2026):
        raise ValueError("A single audited season (2025 or 2026) is required")
    try:
        page=int(request.args.get("page","1"))
    except ValueError as exc:
        raise ValueError("page must be an integer") from exc
    if not 1 <= page <= 1000:
        raise ValueError("page must be between 1 and 1000")
    outcome=request.args.get("outcome","")
    if outcome not in video_review.OUTCOMES:
        raise ValueError("Invalid video outcome")
    filters=validate_filters(season=year, **{key:request.args.get(key) for key in
        ("pitcher_hand","batter_side","count","count_group","zones","date_from","date_to","group_by","bucket","team","opponent","home_away")})
    result=video_review.video_page(mlbam_id,year,filters,page,outcome)
    if result is None:
        return jsonify(error="hitter_season_not_found"),404
    return jsonify(result)


def clip(mlbam_id,pitch_id):
    url=video_review.clip_for_pitch(mlbam_id,pitch_id)
    if not url:
        return jsonify(message="Inline video is unavailable"),404
    return jsonify(clip_url=url)


def register_video_routes(api):
    api.add_url_rule("/hitters/<int:mlbam_id>/videos", "hitter_videos", videos, methods=["GET"])
    api.add_url_rule("/hitters/<int:mlbam_id>/videos/<pitch_id>/clip", "hitter_video_clip", clip, methods=["GET"])
