"""Reuse existing season stats, frozen model outputs and qualified league references."""
from functools import lru_cache
from pathlib import Path
import csv
import hashlib
import io
import json

from app.services.phase2_queries import get_stats
from app.services.performance_percentiles import load_reference, ranks
from app.services.phase7_scores import season_scores
from app.services.swing_mechanics import model_profiles
from app.services.overview_evidence import apply_history, performance_history, record
from app.services.overview_contract import card, compare_cards, finite

PROJECTION = Path(__file__).resolve().parents[1] / "projection_lab"


@lru_cache(maxsize=2)
def _projection_rows(path, mtime_ns):
    folder = Path(path)
    manifest = json.loads((folder / "frozen_manifest.json").read_text(encoding="utf-8"))
    raw = (folder / "frozen_F_2027.csv").read_bytes()
    if (
        manifest.get("status") != "F_FROZEN_EXPERIMENTAL"
        or manifest.get("forecast_year") != 2027
        or manifest.get("training_cutoff") != 2026
        or hashlib.sha256(raw).hexdigest() != manifest.get("sha256")
    ):
        raise ValueError("Invalid frozen projection")
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    result = {}
    for row in rows:
        pid = int(row["MLBAM_ID"])
        value = float(row["forecast_wOBA"])
        if pid in result or int(row["year"]) != 2027 or not finite(value):
            raise ValueError("Invalid frozen projection row")
        result[pid] = value
    if len(result) != manifest.get("rows"):
        raise ValueError("Incomplete frozen projection")
    return result


def projection_value(pid, season):
    if season != 2026:
        return None
    try:
        stamp = max(
            (PROJECTION / name).stat().st_mtime_ns
            for name in ("frozen_manifest.json", "frozen_F_2027.csv")
        )
        return _projection_rows(str(PROJECTION), stamp).get(pid)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def season_cards(pid, season):
    stats = get_stats(pid, season, None)
    if stats is None or not stats.get("counts", {}).get("pitches"):
        return None
    reference = load_reference(season)
    ranks_by_key = ranks(reference, pid, "overall", stats)
    member = (
        reference.get("cohorts", {}).get("overall", {}).get("members", {}).get(str(pid))
        if reference else None
    )
    counts = stats.get("counts", {})
    qualified = bool(
        member and member[:2] == [counts.get("pitches"), counts.get("pa")]
    )
    fg = stats.get("published_fangraphs", {})
    fg_values = fg.get("values", {}) if fg.get("status") == "published_full_season" else {}
    result = [card("wrc_plus", "wRC+", fg_values.get("wrc_plus"), 0,
                   "FanGraphs published season", qualified=qualified)]
    for group, key, label in (
        ("traditional", "woba_fg_weights", "wOBA"),
        ("expected", "xwoba", "xwOBA"),
    ):
        m = stats.get(group, {}).get(key, {})
        result.append(card(key, label, m.get("value") if m.get("status") == "ok" else None,
                           3, m.get("source") or "existing hitter " + key,
                           qualified=key in ranks_by_key))
    result.append(card("forecast_woba", "2027 Proj. wOBA", projection_value(pid, season), 3,
                       "Frozen experimental 2027 forecast"))
    scores = season_scores(pid, season)
    for key, label, value_key in (
        ("decision_plus", "Decision+", "display_index"),
        ("respected_plus", "Respected+", "score"),
    ):
        score = scores.get(key, {})
        value = score.get(value_key) if score.get("status") == "retrospective_export" else None
        # Cross-season model-version comparability is not yet certified.
        result.append(card(key, label, value, 0, "Certified retrospective " + label))
    try:
        profiles = model_profiles(pid, season)
    except (OSError, ValueError, KeyError, TypeError):
        profiles = []
    for key, label in (("contact_rate", "cSwing+"), ("xwobacon", "dSwing+")):
        if not profiles:
            result.append(card(key, label, None, 0, "Descriptive Swing+ v1"))
        for profile in sorted(profiles, key=lambda p: p["side"]):
            score = profile.get("scores", {}).get(key, {})
            result.append(card(key, label, score.get("oof_plus"), 0,
                               "Descriptive Swing+ v1 season/side",
                               qualified=False, side=profile["side"]))
    return result


def build_overview(pid, season):
    current = season_cards(pid, season)
    if current is None:
        return None
    # Local prior season is optional; the public 2026 snapshot has no 2025 pitch rows.
    previous = season_cards(pid, season - 1) if season == 2026 else None
    cards = compare_cards(current, previous or [], season - 1)
    evidence = record("hitter", pid, season)
    cards = apply_history(cards, evidence, "hitter", season)
    return {"player_id": pid, "season": season, "scope": "full_season", "metrics": cards,
            "performance_history": performance_history(evidence, "hitter", season)}
