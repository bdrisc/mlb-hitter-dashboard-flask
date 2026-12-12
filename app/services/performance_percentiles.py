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
SCHEMA = 3
QUALIFICATION = '2.2 PA/team game; ceil full cutoff; observed PA share; minimum 30 split PA'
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
TABLE_KEYS = frozenset(('xwoba', 'chase_pct', 'whiff_pct',
                        'hard_hit_pct', 'barrel_pct', 'avg_ev'))
METRICS = HIGH | LOW | TABLE_KEYS
GROUPS = ('traditional', 'discipline', 'contact_quality', 'expected',
          'batted_ball', 'bat_tracking')
SIDE_SCOPES = tuple(f'side:{b}' for b in 'LR')
MATCH_SCOPES = tuple(f'match:{b}:{p}' for b in 'LR' for p in 'LR')
BASE_SCOPES = (
    'overall', *SIDE_SCOPES, *MATCH_SCOPES,
    *(f'count:{g}' for g in COUNT_GROUPS), 'venue:home', 'venue:away',
)
SCOPES = frozenset((*BASE_SCOPES, *(f'{s}|family:{f}' for s in BASE_SCOPES for f in FAMILIES)))


def reference_path(season):
    return ROOT / 'data' / 'reference' / f'hitter_performance_percentiles_{season}.json'


def full_threshold(games):
    # Minimum actual PA needed to reach the requested 2.2 PA/team game.
    return (22 * games + 9) // 10


def split_threshold(full_min, sample_pa, base_pa):
    if not 0 < sample_pa <= base_pa:
        raise ValueError('Invalid observed split PA share')
    return max(MIN_PA, (full_min * sample_pa + base_pa - 1) // base_pa)


def qualification_base(scope):
    """Same batting-side population for matchup shares; total league otherwise."""
    base = scope.split('|', 1)[0]
    if base.startswith('match:'):
        return 'side:' + base.split(':')[1]
    return 'overall'


def observed_batting_side(rows, filters):
    """Use actual batting side, not the roster's L/R/S designation.

    Determine the side before a family drilldown so the comparison population
    stays consistent throughout the report. Mixed/unknown sides are unranked.
    """
    hand = filters.get('pitcher_hand')
    if not hand:
        return None
    sides = {r.get('batter_side') for r in rows if r.get('pitcher_throws') == hand}
    if sides == {'L'}:
        return 'L'
    if sides == {'R'}:
        return 'R'
    return None


def base_scope(filters, observed_side=None):
    if any(filters.get(k) for k in ('zones', 'team', 'opponent', 'date_from', 'date_to')):
        return None
    hand, side = filters.get('pitcher_hand'), filters.get('batter_side')
    count, venue = filters.get('count'), filters.get('home_away')
    if sum(bool(x) for x in (hand or side, count, venue)) > 1:
        return None
    if hand and side:
        return f'match:{side}:{hand}'
    if hand:
        return f'match:{observed_side}:{hand}' if observed_side in ('L', 'R') else None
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


def scope_key(filters, observed_side=None, *, family=None):
    scope = base_scope(filters, observed_side)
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
    if (data.get('schema') != SCHEMA or data.get('season') != season
            or data.get('qualification') != QUALIFICATION
            or data.get('coverage') != list(expected) or set(data.get('cohorts', {})) != SCOPES):
        raise ValueError('Invalid hitter percentile reference coverage or inventory')
    cohorts = data['cohorts']
    if len(cohorts['overall']['members']) < 100:
        raise ValueError('Incomplete overall qualified population')
    total_pa = data['physical_pa']
    if type(total_pa) is not int or total_pa <= 0:
        raise ValueError('Invalid league physical PA total')
    side_pa = {side: cohorts['side:' + side]['pa_share'][0] for side in ('L', 'R')}
    if sum(side_pa.values()) != total_pa:
        raise ValueError('Batting-side PA totals do not reconcile')
    for side in ('L', 'R'):
        if sum(cohorts[f'match:{side}:{hand}']['pa_share'][0] for hand in ('L', 'R')) != side_pa[side]:
            raise ValueError('Handedness-matchup PA totals do not reconcile')
    # The live venue filter excludes rows whose original inning half is
    # missing. Do not guess venue or quietly drop those PAs from the league base.
    venue_missing = data['venue_missing']
    missing_rows, missing_pa = venue_missing['pitch_rows'], venue_missing['pa']
    if (type(missing_rows) is not int or type(missing_pa) is not int
            or not 0 <= missing_pa <= missing_rows <= expected[2]
            or missing_pa > total_pa):
        raise ValueError('Invalid missing-venue inventory')
    if (sum(cohorts['venue:' + v]['pa_share'][0] for v in ('home', 'away'))
            + missing_pa != total_pa):
        raise ValueError('Venue PA totals do not reconcile')
    schedule = data['schedule_audit']
    if (type(schedule['conservative_hitters']) is not int
            or not 0 <= schedule['conservative_hitters'] <= expected[1]
            or type(schedule['unknown_team_rows']) is not int
            or schedule['unknown_team_rows'] != missing_rows):
        raise ValueError('Invalid team schedule audit')
    count_pa = data['count_pa']
    all_counts = {f'{b}-{s}' for b in range(4) for s in range(3)}
    if (set(count_pa) != all_counts
            or any(type(n) is not int or n < 0 for n in count_pa.values())
            or sum(count_pa.values()) != total_pa):
        raise ValueError('Individual-count PA totals do not reconcile')
    for group, counts in COUNT_GROUPS.items():
        if cohorts['count:' + group]['pa_share'][0] != sum(count_pa[c] for c in counts.split(',')):
            raise ValueError('Count group PA totals do not reconcile')
    for scope, cohort in cohorts.items():
        members, metrics = cohort['members'], cohort['metrics']
        share = cohort['pa_share']
        if (len(share) != 2 or any(type(x) is not int for x in share)
                or not 0 < share[0] <= share[1]):
            raise ValueError('Invalid scope PA share')
        base = qualification_base(scope)
        if scope != 'overall':
            expected_base = total_pa if base == 'overall' else side_pa[base[-1]]
            if share[1] != expected_base:
                raise ValueError('Incorrect league split denominator')
        elif share[0] != share[1]:
            raise ValueError('Overall PA share must be 100%')
        for pid, row in members.items():
            if (not pid.isdigit() or len(row) != 4 or any(type(x) is not int for x in row)
                    or not 0 < row[2] <= row[1] <= row[0] or row[3] not in (161, 162)):
                raise ValueError('Invalid qualified sample')
            minimum = full_threshold(row[3])
            if scope != 'overall':
                minimum = split_threshold(minimum, *share)
            if row[2] != minimum:
                raise ValueError('Invalid qualification cutoff')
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


def attach_percentiles(result, pid, observed_side=None):
    ref = load_reference(result['season'])
    filters = result['filters']
    scope = scope_key(filters, observed_side)
    result['percentiles'] = ranks(ref, pid, scope, result['stats'])
    if result['group_by'] == 'families':
        for group in result['groups']:
            # The group table is evaluated before the focus-bucket drilldown.
            stats = {**group, 'counts': {'pitches': group['pitches'], 'pa': group['pa_ended']}}
            group['percentiles'] = ranks(
                ref, pid, scope_key(filters, observed_side, family=group['key']), stats, table=True
            )
    return result
