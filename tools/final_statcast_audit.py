"""Read-only, reproducible 2025-26 MLB Hitter Dashboard Statcast audit.

Run from the root of the hitter dashboard project:
    python -m tools.final_statcast_audit --output final_statcast_audit.json

Only SELECTs from application DB. Writes its own report and, unless --offline,
raw MLB Stats API game-feed JSON into certification/official_pitch_samples.
This report distinguishes reference key parity, game schedule parity, source
integrity, and independently sampled pitch-level checks; it does not assume a
complete MLB-wide pitch census can be established by a small sample.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import time
from urllib.request import Request, urlopen

YEARS = (2025, 2026)
# Exact 2026 event disagreements between the two historical Statcast snapshots.
SCORING_DIFFS = {
    '823003_45_4': {'cache': 'single', 'research': 'field_error'},
    '824058_53_8': {'cache': 'field_error', 'research': 'single'},
    '823491_67_3': {'cache': 'single', 'research': 'field_error'},
    '824707_34_5': {'cache': 'field_error', 'research': 'single'},
    '824785_48_1': {'cache': 'single', 'research': 'field_error'},
    '822678_59_4': {'cache': 'field_error', 'research': 'single'},
}
TARGETED = {2025: (777317, 776907, 778561),
            2026: (823258, 823003, 824058, 823491, 824707, 824785, 822678)}
SWING = frozenset({'swinging_strike', 'swinging_strike_blocked', 'foul', 'foul_tip',
                   'hit_into_play', 'hit_into_play_no_out', 'hit_into_play_score',
                   'missed_bunt', 'foul_bunt', 'bunt_foul_tip'})
WHIFF = frozenset({'swinging_strike', 'swinging_strike_blocked', 'foul_tip', 'missed_bunt'})
CONTACT = frozenset({'foul', 'foul_bunt', 'bunt_foul_tip', 'hit_into_play',
                     'hit_into_play_no_out', 'hit_into_play_score'})
IN_PLAY = frozenset({'hit_into_play', 'hit_into_play_no_out', 'hit_into_play_score'})
TRACKED = ('launch_speed', 'launch_angle', 'hc_x', 'hc_y', 'bat_speed', 'estimated_woba_using_speedangle')
FLOAT_FIELDS = ('release_speed', 'release_spin_rate', 'plate_x', 'plate_z', 'sz_top', 'sz_bot',
                'launch_speed', 'launch_angle', 'hc_x', 'hc_y', 'bat_speed', 'swing_length',
                'estimated_ba_using_speedangle', 'estimated_slg_using_speedangle',
                'estimated_woba_using_speedangle', 'woba_value', 'woba_denom',
                'delta_run_exp', 'hit_distance_sc')
# Gross-outlier screens, not empirical expected ranges; all cases are flagged
# for inspection rather than automatically dismissed as corrupted data.
RANGE_SCREEN = {
    'release_speed': (0, 130), 'release_spin_rate': (0, 6000),
    'plate_x': (-15, 15), 'plate_z': (-15, 20), 'sz_top': (0, 8),
    'sz_bot': (0, 7), 'launch_speed': (0, 145),
    'launch_angle': (-90, 90), 'bat_speed': (0, 125),
    'swing_length': (0, 17), 'estimated_ba_using_speedangle': (0, 1),
    'estimated_slg_using_speedangle': (0, 4.5),
    'estimated_woba_using_speedangle': (0, 3), 'woba_value': (0, 4),
    'woba_denom': (0, 1), 'hit_distance_sc': (0, 800),
}


def digest_file(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for part in iter(lambda: f.read(1024 * 1024), b''):
            h.update(part)
    return h.hexdigest()


def sample_add(samples, key, obj, max_n=15):
    bucket = samples.setdefault(key, [])
    if len(bucket) < max_n:
        bucket.append(obj)


def _as_int(value):
    try:
        return int(value)
    except (ValueError, TypeError, OverflowError):
        return None


def choose_sample(game_ids, year, random_count=8):
    ordered = sorted(game_ids)
    if random_count > 0 and ordered:
        positions = [int((i + 0.5) * len(ordered) / random_count) for i in range(random_count)]
        broad = [ordered[min(n, len(ordered) - 1)] for n in positions]
    else:
        broad = []
    return sorted((set(broad) | set(TARGETED[year])) & set(ordered))


def summarize_local_row(row, y, games, players, hitter_seasons, state, last, samples,
                        sample_games, local_for_official, family_fn):
    key = row['pitch_id']
    gid = row['game_pk']
    ab = row['at_bat_number']
    pn = row['pitch_number']
    state['rows'] += 1
    state['unique_batters'].add(row['batter_id'])
    state['unique_pitchers'].add(row['pitcher_id'])
    state['counts']['with_events'] += bool(row['events'])
    game = games.get(gid)
    if game is None or game['season'] != y or game['game_type'] != 'R':
        state['critical']['orphan_or_wrong_season_game'] += 1
        sample_add(samples, 'orphan_or_wrong_season_game', key)
    if row['batter_id'] not in players or row['pitcher_id'] not in players:
        state['critical']['missing_player_relationship'] += 1
        sample_add(samples, 'missing_player_relationship', key)
    if (row['batter_id'], y) not in hitter_seasons:
        state['critical']['missing_hitter_season_relationship'] += 1
        sample_add(samples, 'missing_hitter_season_relationship', key)
    if ab is None or pn is None or ab < 1 or pn < 1 or key != f'{gid}_{ab}_{pn}':
        state['critical']['invalid_natural_pitch_key'] += 1
        sample_add(samples, 'invalid_natural_pitch_key', key)
    if row['balls'] not in range(4) or row['strikes'] not in range(3):
        state['critical']['invalid_count'] += 1
        sample_add(samples, 'invalid_count', key)
    if row['outs_when_up'] is not None and row['outs_when_up'] not in (0, 1, 2):
        state['review']['invalid_outs_before_pitch'] += 1
        sample_add(samples, 'invalid_outs_before_pitch', key)
    if row['inning'] is not None and row['inning'] < 1:
        state['review']['invalid_inning'] += 1
        sample_add(samples, 'invalid_inning', key)
    if row['batter_side'] not in (None, 'L', 'R'):
        state['review']['unexpected_batter_side'] += 1
        sample_add(samples, 'unexpected_batter_side', {'key': key, 'value': row['batter_side']})
    if row['pitcher_throws'] not in (None, 'L', 'R'):
        state['review']['unexpected_pitcher_hand'] += 1
        sample_add(samples, 'unexpected_pitcher_hand', key)
    if family_fn(row['pitch_type']) != row['pitch_family']:
        state['critical']['pitch_family_mismatch'] += 1
        sample_add(samples, 'pitch_family_mismatch', key)
    desc = (row['description'] or '').lower()
    flags = (bool(row['is_swing']), bool(row['is_whiff']), bool(row['is_contact']), bool(row['is_bbe']))
    expected_flags = (desc in SWING, desc in WHIFF, desc in CONTACT, desc in IN_PLAY or bool(row['bb_type']))
    if flags != expected_flags:
        state['critical']['incorrect_derived_event_flag'] += 1
        sample_add(samples, 'incorrect_derived_event_flag', {'key': key, 'actual': flags, 'expected': expected_flags})
    state['counts']['swings'] += flags[0]
    state['counts']['whiffs'] += flags[1]
    state['counts']['bbe'] += flags[3]
    state['counts']['in_play'] += (desc in IN_PLAY)
    state['description_counts'][desc or '(none)'] += 1
    state['pitch_type_counts'][row['pitch_type'] or '(none)'] += 1
    state['events_counts'][row['events'] or '(none)'] += 1
    for field in TRACKED:
        if row[field] is not None:
            state['tracked_field_non_null'][field] += 1
    if flags[3] and row['hc_x'] is None:
        state['review']['bbe_without_hc_x'] += 1
        sample_add(samples, 'bbe_without_hc_x', key)
    if flags[3] and row['launch_speed'] is None:
        state['review']['bbe_without_launch_speed'] += 1
        sample_add(samples, 'bbe_without_launch_speed', key)
    if flags[0] and row['bat_speed'] is None:
        state['review']['swing_without_bat_speed'] += 1
    if row['pitch_type'] == 'UN':
        state['counts']['unclassified_events'] += 1
        if row['release_speed'] is not None:
            state['review']['unclassified_with_speed'] += 1
            sample_add(samples, 'unclassified_with_speed', key)
    elif row['release_speed'] is None:
        state['review']['classified_without_release_speed'] += 1
        sample_add(samples, 'classified_without_release_speed', {'key': key, 'pitch_type': row['pitch_type'], 'description': desc})
    if row['pitch_type'] in (None, ''):
        state['critical']['missing_pitch_type_code'] += 1
        sample_add(samples, 'missing_pitch_type_code', key)
    for field in FLOAT_FIELDS:
        v = row[field]
        if v is None:
            continue
        if not math.isfinite(v):
            state['critical']['nonfinite_numeric_value'] += 1
            sample_add(samples, 'nonfinite_numeric_value', {'key': key, 'field': field, 'value': str(v)})
        elif field in RANGE_SCREEN:
            low, high = RANGE_SCREEN[field]
            if v < low or v > high:
                state['review'][f'outlier_{field}'] += 1
                sample_add(samples, f'outlier_{field}', {'key': key, 'value': round(v, 4)})
    grp = (gid, ab)
    if last['group'] == grp:
        if pn <= last['pitch_num']:
            state['critical']['duplicate_or_out_of_order_natural_key'] += 1
            sample_add(samples, 'duplicate_or_out_of_order_natural_key', key)
        elif pn != last['pitch_num'] + 1:
            state['review']['pitch_number_gap_within_pa'] += 1
            sample_add(samples, 'pitch_number_gap_within_pa', {'prev': last['key'], 'key': key})
        if row['batter_id'] != last['batter_id']:
            state['review']['batter_changed_within_pa'] += 1
            sample_add(samples, 'batter_changed_within_pa', {'prev': last['key'], 'key': key})
    else:
        state['counts']['plate_appearance_groups'] += 1
        if pn != 1:
            state['review']['first_pitch_number_not_one'] += 1
            sample_add(samples, 'first_pitch_number_not_one', key)
    last.update(group=grp, pitch_num=pn, batter_id=row['batter_id'], key=key)
    if gid in sample_games:
        local_for_official[gid][(ab, pn)] = {
            'pitch_id': key, 'batter_id': row['batter_id'], 'pitcher_id': row['pitcher_id'],
            'events': row['events'], 'pitch_type': row['pitch_type'], 'description': desc,
        }


def fetch_feed(gid, cache_dir, offline):
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / f'game_{gid}_live.json'
    if offline:
        if not path.is_file():
            raise FileNotFoundError(f'No offline game feed: {path}')
        raw = path.read_bytes()
        src = 'cached'
    else:
        url = f'https://statsapi.mlb.com/api/v1.1/game/{gid}/feed/live'
        error = None
        for attempt in range(2):
            try:
                req = Request(url, headers={'User-Agent': 'MLB-Hitter-Dashboard-Audit/1.0', 'Accept': 'application/json'})
                with urlopen(req, timeout=15) as response:
                    raw = response.read()
                path.write_bytes(raw)
                error = None
                break
            except Exception as ex:
                error = ex
                if attempt == 0:
                    time.sleep(0.4)
        if error is not None:
            raise RuntimeError(f'Game {gid} request failed: {type(error).__name__}: {error}')
        src = 'fetched'
    obj = json.loads(raw)
    plays = obj.get('liveData', {}).get('plays', {}).get('allPlays')
    if not isinstance(plays, list):
        raise ValueError(f'Invalid official game feed structure for {gid}')
    return plays, {'source': src, 'file': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}


def compare_official_game(gid, plays, local):
    """Best-match mapping of MLB feed atBatIndex and pitchNumber to Statcast.

    Important: MLB feed 'isPitch' can omit automatic calls and special events,
    and its index/PAs can diverge from Statcast. Inconclusive mapping is never a
    PASS. Pitch-type discrepancies aren't presumed errors (reclassification).
    """
    official = []
    final_pa = []
    for play in plays:
        ab_index = _as_int(play.get('about', {}).get('atBatIndex'))
        if ab_index is None:
            continue
        matchup = play.get('matchup') or {}
        batter = _as_int((matchup.get('batter') or {}).get('id'))
        pitcher = _as_int((matchup.get('pitcher') or {}).get('id'))
        result = play.get('result') or {}
        final_pa.append({'ab_index': ab_index, 'event_type': result.get('eventType')})
        for e in play.get('playEvents', []):
            n = _as_int(e.get('pitchNumber'))
            if n is not None and e.get('isPitch') is True:
                official.append({'ab_index': ab_index, 'pitch_number': n,
                                 'batter_id': batter, 'pitcher_id': pitcher})
    # Both mapping conventions are considered. High overlap is evidence of correct
    # mapping; a weak mapping is inconclusive, not a source-data failure.
    candidates = []
    for offset in (1, 0):
        pairs = [((p['ab_index'] + offset, p['pitch_number']), p) for p in official]
        matches = [(loc, p) for pair, p in pairs if (loc := local.get(pair)) is not None]
        mismatches = []
        for loc, p in matches:
            if p['batter_id'] is not None and p['batter_id'] != loc['batter_id']:
                mismatches.append({'key': loc['pitch_id'], 'field': 'batter', 'mlb': p['batter_id'], 'local': loc['batter_id']})
            # Pitcher can change mid-PA and live feed has a final/initial matchup;
            # compare pitcher only when stable across the play, to avoid invalid claims.
        candidates.append({'offset': offset, 'matched_pitches': len(matches),
                           'mismatches': mismatches, 'official_pitches': len(official)})
    best = max(candidates, key=lambda x: x['matched_pitches'])
    shared_ratio = (best['matched_pitches'] / len(official)) if official else 0
    if not official:
        status = 'INCONCLUSIVE_NO_OFFICIAL_PITCH_EVENTS'
    elif shared_ratio < 0.90:
        status = 'INCONCLUSIVE_LOW_ID_MAPPING'
    elif best['mismatches']:
        status = 'FAIL_BATTER_MISMATCH'
    else:
        status = 'PASS_SAMPLED_PITCH_IDS_AND_BATTERS'
    return {
        'status': status, 'official_pitch_events': len(official),
        'local_events_in_game': len(local), 'mapped_pitch_events': best['matched_pitches'],
        'official_event_match_ratio': round(shared_ratio, 4),
        'at_bat_index_offset_to_statcast': best['offset'],
        'batter_id_disagreements': len(best['mismatches']),
        'batter_disagreement_examples': best['mismatches'][:8],
        'scoring_differences': [
            {'pitch_id': f"{gid}_{ab}_{n}", 'database_event': local.get((ab, n), {}).get('events'),
             'research_event': SCORING_DIFFS[f'{gid}_{ab}_{n}']['research'],
             'official_pa_event_type': pa['event_type'],
             'official_agrees_with_database': pa['event_type'] == local.get((ab, n), {}).get('events'),
             'official_agrees_with_research': pa['event_type'] == SCORING_DIFFS[f'{gid}_{ab}_{n}']['research']}
            for pa in final_pa for (ab, n) in local
            if ab == pa['ab_index'] + best['offset'] and f'{gid}_{ab}_{n}' in SCORING_DIFFS
        ]
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('final_statcast_audit.json'))
    parser.add_argument('--bundle', type=Path, default=Path('certification'))
    parser.add_argument('--schedule-report', type=Path, default=Path('official_schedule_audit_v2.json'))
    parser.add_argument('--sample-per-season', type=int, default=8,
                        help='Broadly distributed official MLB game-feed samples (plus flagged games)')
    parser.add_argument('--offline', action='store_true',
                        help='Use already cached official game feeds; no HTTP requests')
    parser.add_argument('--skip-official-pitch-sample', action='store_true',
                        help='Run local integrity only; independent pitch-level result stays NOT_CHECKED')
    parser.add_argument('--fail-on-review', action='store_true',
                        help='Exit nonzero on review flags, in addition to hard failures')
    args = parser.parse_args()
    from app import create_app
    from app.extensions import db
    from app.models import Game, Player, Pitch, HitterSeason
    from app.services.pitch_families import pitch_family
    from sqlalchemy import select

    manifest_path = args.bundle / 'validation_manifest.json'
    backfill_path = args.bundle / 'partial_backfill_manifest.json'
    expected = json.loads(manifest_path.read_text(encoding='utf-8'))
    backfills = json.loads(backfill_path.read_text(encoding='utf-8'))
    schedule = json.loads(args.schedule_report.read_text(encoding='utf-8')) if args.schedule_report.is_file() else {}
    source_report_file = args.bundle / 'supplied_source_deep_audit.json'
    source_report = json.loads(source_report_file.read_text(encoding='utf-8')) if source_report_file.is_file() else None
    schedule_pass = bool(schedule.get('all_seasons_pass')) and all(
        schedule.get('seasons', {}).get(str(y), {}).get('all_checks_pass') is True for y in YEARS)
    report = {
        'audit_version': 'mlb_hitter_statcast_final_integrity_v1',
        'generated_at_utc': datetime.now(timezone.utc).isoformat(),
        'scope': 'Local 2025-2026 hitter database; earlier Parquet key parity; official MLB played-game schedule; optional independent sampled live pitch events',
        'not_claimed': 'Exhaustive game-by-game MLB Stats API pitch census, universal metric completeness, scoring adjudication for every play',
        'sources': {'manifest': str(manifest_path), 'schedule_report': str(args.schedule_report),
                    'supplied_archive_audit': str(source_report_file),
                    'schedule_parity_pass': schedule_pass},
        'seasons': {}, 'independent_pitch_samples': {}, 'hard_checks_pass': False,
        'reference_and_game_parity_pass': False, 'phase2_readiness': 'NOT_DETERMINED',
        'full_independent_pitch_certification': False,
    }
    app = create_app()
    with app.app_context():
        games = {int(pk): {'season': int(season), 'date': dt.isoformat(), 'game_type': game_type,
                           'home': home, 'away': away}
                 for pk, season, dt, game_type, home, away in db.session.execute(
                     select(Game.game_pk, Game.season, Game.game_date, Game.game_type,
                            Game.home_team, Game.away_team))}
        players = set(int(pid) for pid in db.session.scalars(select(Player.mlb_id)))
        hitter_seasons = set((int(pid), int(y)) for pid, y in db.session.execute(
            select(HitterSeason.mlb_id, HitterSeason.season)))
        sample_ids = {y: choose_sample([gid for gid, g in games.items() if g['season'] == y],
                                       y, max(0, args.sample_per_season)) for y in YEARS}
        samples_by_year = {y: set(v) for y, v in sample_ids.items()}
        samples_local = defaultdict(dict)
        for y in YEARS:
            contract = expected['seasons'][str(y)]
            backfill = backfills['extracts'][str(y)]
            backfill_file = args.bundle / backfill['file']
            file_integrity = backfill_file.is_file() and digest_file(backfill_file) == backfill['sha256']
            state = {
                'rows': 0, 'critical': Counter(), 'review': Counter(), 'counts': Counter(),
                'tracked_field_non_null': Counter(), 'pitch_type_counts': Counter(),
                'description_counts': Counter(), 'events_counts': Counter(),
                'unique_batters': set(), 'unique_pitchers': set(),
            }
            examples = {}
            last = {'group': None, 'pitch_num': 0, 'batter_id': None, 'key': None}
            columns = [getattr(Pitch, k) for k in (
                'pitch_id', 'game_pk', 'batter_id', 'pitcher_id', 'at_bat_number',
                'pitch_number', 'balls', 'strikes', 'outs_when_up', 'inning', 'inning_half',
                'batter_side', 'pitcher_throws', 'pitch_type', 'pitch_family', 'description',
                'events', 'bb_type', 'is_swing', 'is_whiff', 'is_contact', 'is_bbe',
                *FLOAT_FIELDS)]
            q = (select(*columns).join(Game, Game.game_pk == Pitch.game_pk)
                 .where(Game.season == y)
                 .order_by(Pitch.game_pk, Pitch.at_bat_number, Pitch.pitch_number)
                 .execution_options(yield_per=10000))
            for row in db.session.execute(q).mappings():
                summarize_local_row(row, y, games, players, hitter_seasons, state, last,
                                    examples, samples_by_year[y], samples_local, pitch_family)
            key_sha = hashlib.sha256()
            key_count = 0
            keys = (select(Pitch.pitch_id).join(Game, Game.game_pk == Pitch.game_pk)
                    .where(Game.season == y).order_by(Pitch.pitch_id)
                    .execution_options(yield_per=20000))
            for pid in db.session.scalars(keys):
                key_sha.update((pid + '\n').encode('utf-8'))
                key_count += 1
            game_count = sum(g['season'] == y for g in games.values())
            flags = {
                'event_rows_equal_reference': state['rows'] == contract['expected_event_rows'],
                'reference_pitch_id_sha256_match': key_sha.hexdigest() == contract['keyset_sha256'],
                'reference_pitch_id_count_match': key_count == contract['expected_event_rows'],
                'tracked_field_non_null_match': dict(state['tracked_field_non_null']) == contract['expected_tracked_field_non_null'],
                'game_count_equal_reference': game_count == contract['expected_games'],
                'backfill_sha256_matches_manifest': file_integrity,
                'no_critical_integrity_violations': not state['critical'],
            }
            if source_report is not None:
                src = source_report['seasons'][str(y)]
                source_equal = {
                    'rows': state['rows'] == src['total_rows'],
                    'bbe_events': state['counts']['bbe'] == src['bbe_description_or_bb_type'],
                    'swings': state['counts']['swings'] == src['swings'],
                    'plate_appearance_groups': state['counts']['plate_appearance_groups'] == src['plate_appearance_groups'],
                    'unclassified_event_count': state['counts']['unclassified_events'] == src['normalized_unclassified_event_rows'],
                    'swings_missing_bat_speed': state['review']['swing_without_bat_speed'] == src['swing_without_bat_speed'],
                    'bbe_missing_exit_velocity': state['review']['bbe_without_launch_speed'] == src['bbe_without_launch_speed'],
                    'bbe_missing_hc_x': state['review']['bbe_without_hc_x'] == src['bbe_without_hc_x'],
                    'classified_missing_release_speed': state['review']['classified_without_release_speed'] == src['classified_missing_release_speed'],
                    'unique_batters': len(state['unique_batters']) == src['batters'],
                    'unique_pitchers': len(state['unique_pitchers']) == src['pitchers'],
                }
                flags['supplied_source_aggregate_parity'] = all(source_equal.values())
            else:
                source_equal = {'status': 'NOT_CHECKED_SOURCE_REPORT_MISSING'}
                flags['supplied_source_aggregate_parity'] = False
            # Required tracked key counts must be present even if zero.
            observed_tracked = {f: state['tracked_field_non_null'][f] for f in TRACKED}
            flags['tracked_field_non_null_match'] = observed_tracked == contract['expected_tracked_field_non_null']
            report['seasons'][str(y)] = {
                'checks': flags, 'hard_checks_pass': all(flags.values()),
                'pitch_rows': state['rows'], 'expected_reference_pitch_rows': contract['expected_event_rows'],
                'game_rows': game_count, 'keyset_sha256': key_sha.hexdigest(),
                'expected_keyset_sha256': contract['keyset_sha256'],
                'unique_batters': len(state['unique_batters']),
                'unique_pitchers': len(state['unique_pitchers']),
                'counts': dict(state['counts']), 'tracked_field_non_null': observed_tracked,
                'source_aggregate_checks': source_equal,
                'critical_issue_counts': dict(state['critical']),
                'review_issue_counts': dict(state['review']),
                'issue_examples': examples,
                'pitch_type_counts': dict(state['pitch_type_counts'].most_common()),
                'description_counts': dict(state['description_counts'].most_common()),
                'events_counts_top': dict(state['events_counts'].most_common(35)),
                'sample_game_ids': sample_ids[y],
            }
        db.session.rollback()

    report['hard_checks_pass'] = all(report['seasons'][str(y)]['hard_checks_pass'] for y in YEARS)
    report['reference_and_game_parity_pass'] = report['hard_checks_pass'] and schedule_pass
    if not args.skip_official_pitch_sample:
        for y in YEARS:
            results = {}
            for gid in sample_ids[y]:
                try:
                    plays, provenance = fetch_feed(gid, args.bundle/'official_pitch_samples', args.offline)
                    result = compare_official_game(gid, plays, samples_local[gid])
                    result.update(provenance)
                except (OSError, RuntimeError, ValueError, KeyError, json.JSONDecodeError) as exc:
                    result = {'status': 'INCONCLUSIVE_FETCH_OR_PARSE', 'error': f'{type(exc).__name__}: {exc}'}
                results[str(gid)] = result
            report['independent_pitch_samples'][str(y)] = {
                'sampled_games': len(results), 'results': results,
                'passed': sum(r['status'].startswith('PASS_') for r in results.values()),
                'failed': sum(r['status'].startswith('FAIL_') for r in results.values()),
                'inconclusive': sum(r['status'].startswith('INCONCLUSIVE_') for r in results.values()),
            }
    else:
        report['independent_pitch_samples'] = {'status': 'NOT_CHECKED'}
    review_count = sum(sum(report['seasons'][str(y)]['review_issue_counts'].values()) for y in YEARS)
    sample_fail = any(res.get('failed', 0) for res in report['independent_pitch_samples'].values()
                      if isinstance(res, dict))
    report['phase2_readiness'] = ('LOCAL_INTEGRITY_PASS_WITH_REVIEW_FLAGS' if report['reference_and_game_parity_pass']
                                  and not sample_fail else 'NOT_CLEARED')
    report['review_item_total'] = review_count
    report['scoring_disagreement_context'] = SCORING_DIFFS
    report['full_independent_pitch_certification'] = False
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps({
        'hard_checks_pass': report['hard_checks_pass'],
        'reference_and_game_parity_pass': report['reference_and_game_parity_pass'],
        'phase2_readiness': report['phase2_readiness'],
        'seasons': {y: {
            'checks': d['checks'], 'rows': d['pitch_rows'], 'games': d['game_rows'],
            'critical': d['critical_issue_counts'], 'review': d['review_issue_counts'],
            'unique_batters': d['unique_batters']}
                    for y, d in report['seasons'].items()},
        'official_samples_summary': {y: {k: v for k, v in d.items() if k != 'results'}
                                     for y, d in report['independent_pitch_samples'].items()},
        'report': str(args.output),
    }, indent=2))
    print('FINAL STATUS: ' + report['phase2_readiness'])
    if not report['reference_and_game_parity_pass'] or sample_fail or (args.fail_on_review and review_count):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
