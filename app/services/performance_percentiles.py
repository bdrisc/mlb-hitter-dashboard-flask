"""Shared, frozen full-league hitter percentiles; never rank the public subset."""
from bisect import bisect_left, bisect_right
from functools import lru_cache
from math import isfinite
from pathlib import Path
import json

from app.services.phase3_analysis import COUNT_GROUPS
from app.services.pitch_families import PITCH_FAMILY_ORDER

ROOT = Path(__file__).resolve().parents[2]
COVERAGE = {2025: (2430, 673, 712528), 2026: (2429, 662, 716792)}
FAMILIES = PITCH_FAMILY_ORDER[:3]
MIN_PEERS = 20
MIN_PA = 30
# Positive direction = higher percentile. Batted-ball rates are directional
# conventions, not independent measures of run value.
HIGH = frozenset((
    'iso', 'woba_fg_weights', 'bb_pct', 'z_swing_pct', 'z_contact_pct',
    'o_contact_pct', 'avg_ev', 'ev90', 'hard_hit_pct', 'barrel_pct',
    'sweet_spot_pct', 'xba', 'xslg', 'xwoba', 'line_drive_pct',
    'fly_ball_pct', 'avg_bat_speed',
))
LOW = frozenset((
    'k_pct', 'chase_pct', 'whiff_pct', 'swstr_pct', 'ground_ball_pct', 'popup_pct',
))
TABLE_KEYS = frozenset(('avg', 'slg', 'xwoba', 'chase_pct', 'whiff_pct',
                        'hard_hit_pct', 'barrel_pct', 'avg_ev'))
METRICS = HIGH | LOW | TABLE_KEYS
GROUPS = ('traditional', 'discipline', 'contact_quality', 'expected',
          'batted_ball', 'bat_tracking')
HAND_SCOPES = tuple(f'hand:{b}:{p}' for b in 'LRS' for p in 'LR')
SIDE_SCOPES = tuple(f'side:{b}' for b in 'LR')
MATCH_SCOPES = tuple(f'match:{b}:{p}' for b in 'LR' for p in 'LR')
BASE_SCOPES = (
    'overall', *HAND_SCOPES, *SIDE_SCOPES, *MATCH_SCOPES,
    *(f'count:{g}' for g in COUNT_GROUPS), 'venue:home', 'venue:away',
)
SCOPES = frozenset((*BASE_SCOPES, *(f'{s}|family:{f}' for s in BASE_SCOPES for f in FAMILIES)))


def reference_path(season):
    return ROOT / 'data' / 'reference' / f'hitter_performance_percentiles_{season}.json'


def full_threshold(games):
    # MLB batting-title convention: 3.1 PA per team game, rounded to nearest integer.
    return (31 * games + 5) // 10


def split_threshold(full_min, sample_pa, base_pa):
    return max(MIN_PA, (full_min * sample_pa + base_pa - 1) // base_pa)


def base_scope(filters, bats):
    if any(filters.get(k) for k in ('zones', 'team', 'opponent', 'date_from', 'date_to')):
        return None
    hand, side = filters.get('pitcher_hand'), filters.get('batter_side')
    count, venue = filters.get('count'), filters.get('home_away')
    if sum(bool(x) for x in (hand or side, count, venue)) > 1:
        return None
    if hand and side:
        return f'match:{side}:{hand}'
    if hand:
        return f'hand:{bats}:{hand}' if bats in ('L', 'R', 'S') else None
    if side:
        return f'side:{side}'
    if count:
        for group, counts in COUNT_GROUPS.items():
            if count == counts:
                return f'count:{group}'
        return None
    if venue:
        return f'venue:{venue}'
    return 'overall'


def scope_key(filters, bats, *, family=None):
    scope = base_scope(filters, bats)
    if scope is None:
        return None
    if family is None:
        if filters.get('bucket'):
            if filters.get('group_by') != 'families':
                return None
            family = filters['bucket']
    if family is not None:
        return f'{scope}|family:{family}' if family in FAMILIES else None
    return scope


def metric_values(stats, scope, *, table=False):
    """Use the same displayed value and definition, including published overrides."""
    counts = stats.get('counts', {})
    full = scope == 'overall'
    keys = TABLE_KEYS if table else HIGH | LOW
    tracking = stats.get('published_bat_tracking', {})
    result = {}
    for group in GROUPS:
        measures = stats.get(group, {})
        if group == 'bat_tracking' and full:
            if tracking.get('status') != 'published_full_season':
                continue
            measures = tracking.get('metrics', {})
        for key, measure in measures.items():
            if key not in keys:
                continue
            value = measure.get('value')
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not isfinite(value) or measure.get('status') != 'ok'):
                continue
            denominator = measure.get('denominator')
            if key == 'iso':
                denominator = counts.get('ab')
            if full and group == 'expected':
                if measure.get('source') != 'published_baseball_savant':
                    continue
                denominator = measure.get('source_pa')
            if full and key == 'avg_bat_speed':
                denominator = tracking.get('competitive_swings')
            if key in ('avg_ev', 'ev90'):
                denominator = measure.get('numerator')
            if denominator is None or denominator < MIN_PEERS:
                continue
            result[key] = value
    return result


def percentile(values, value, *, lower=False):
    if len(values) < MIN_PEERS or values[0] == values[-1]:
        return None
    position = 100 * (bisect_left(values, value) + bisect_right(values, value)) / (2 * len(values))
    return round(100 - position if lower else position, 1)


def validate_reference(data, season):
    expected = COVERAGE[season]
    if (data.get('schema') != 1 or data.get('season') != season
            or data.get('coverage') != list(expected) or set(data.get('cohorts', {})) != SCOPES):
        raise ValueError('Invalid hitter percentile reference coverage or inventory')
    cohorts = data['cohorts']
    if len(cohorts['overall']['members']) < 100:
        raise ValueError('Incomplete overall qualified population')
    for scope, cohort in cohorts.items():
        members, metrics = cohort['members'], cohort['metrics']
        share = cohort['pa_share']
        if len(share) != 2 or not 0 <= share[0] <= share[1] or share[1] <= 0:
            raise ValueError('Invalid scope PA share')
        for pid, row in members.items():
            if (not pid.isdigit() or len(row) != 3 or any(type(x) is not int for x in row)
                    or not 0 < row[2] <= row[1] <= row[0]):
                raise ValueError('Invalid qualified sample')
        allowed = METRICS if '|family:' in scope else HIGH | LOW
        if set(metrics) != allowed:
            raise ValueError('Invalid metric inventory')
        for values in metrics.values():
            if (len(values) > len(members)
                    or any(type(v) not in (int, float) or not isfinite(v) for v in values)
                    or values != sorted(values)):
                raise ValueError('Invalid percentile distribution')
    return data


@lru_cache(maxsize=4)
def _load(path, mtime, size, season):
    return validate_reference(json.loads(Path(path).read_text(encoding='utf-8')), season)


def load_reference(season):
    if season not in COVERAGE:
        return None
    path = reference_path(season)
    try:
        st = path.stat()
        return _load(str(path), st.st_mtime_ns, st.st_size, season)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError):
        return None


def ranks(reference, pid, scope, stats, *, table=False):
    if reference is None or scope is None:
        return {}
    cohort = reference['cohorts'].get(scope)
    if not cohort:
        return {}
    counts = stats.get('counts', {})
    sample = cohort['members'].get(str(pid))
    if sample is None or sample[:2] != [counts.get('pitches'), counts.get('pa')]:
        return {}
    result = {}
    for key, value in metric_values(stats, scope, table=table).items():
        values = cohort['metrics'].get(key, [])
        # A value not present in its own frozen distribution indicates drift.
        pos = bisect_left(values, value)
        if pos == len(values) or values[pos] != value:
            continue
        rank = percentile(values, value, lower=key in LOW)
        if rank is not None:
            result[key] = {'percentile': rank, 'peer_count': len(values), 'scope': scope,
                           'pa': sample[1], 'minimum_pa': sample[2]}
    return result


def attach_percentiles(result, pid, bats):
    ref = load_reference(result['season'])
    filters = result['filters']
    scope = scope_key(filters, bats)
    result['percentiles'] = ranks(ref, pid, scope, result['stats'])
    if result['group_by'] == 'families':
        for group in result['groups']:
            # The group table is evaluated before the focus-bucket drilldown.
            stats = {**group, 'counts': {'pitches': group['pitches'], 'pa': group['pa_ended']}}
            group['percentiles'] = ranks(
                ref, pid, scope_key(filters, bats, family=group['key']), stats, table=True
            )
    return result
