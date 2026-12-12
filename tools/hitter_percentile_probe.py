"""Bounded actual analysis-endpoint probe for rank routing and local installs."""
from app.extensions import db
from app.models import Player
from app.services.performance_percentiles import observed_batting_side, scope_key
from app.services.phase2_queries import analysis_rows, get_phase3_analysis
from app.services.phase3_analysis import COUNT_GROUPS, validate_filters


def collect(app, ids, expected_samples=None):
    result = []
    with app.app_context():
        reps = {}
        for pid in ids:
            player = db.session.get(Player, pid)
            if player is not None and player.bats in ('L', 'R', 'S'):
                reps.setdefault(player.bats, pid)
        if set(reps) != {'L', 'R', 'S'}:
            raise ValueError('Expected left, right and switch-hitting representatives')
        scenarios = [
            {}, *({'pitcher_hand': p} for p in 'LR'),
            *({'batter_side': b} for b in 'LR'),
            *({'batter_side': b, 'pitcher_hand': p} for b in 'LR' for p in 'LR'),
            *({'count_group': g} for g in COUNT_GROUPS),
            {'home_away': 'home'}, {'home_away': 'away'},
            {'bucket': 'Fastballs'}, {'bucket': 'Breaking Balls'},
            {'bucket': 'Offspeed'}, {'count': '0-0'}, {'zones': '1'},
            {'pitcher_hand': 'R', 'home_away': 'home'},
            {'group_by': 'types'}, {'group_by': 'velocity'},
        ]
        for bats, pid in sorted(reps.items()):
            rows = analysis_rows(pid, 2026)
            for params in scenarios:
                filters = validate_filters(season=2026, **params)
                data = get_phase3_analysis(pid, 2026, filters)
                if data is None:
                    raise ValueError(f'Missing analysis for {pid}')
                side = observed_batting_side(rows, filters)
                scope = scope_key(filters, side)
                actual = data['percentiles']
                groups = [{'key': g['key'], 'pitches': g['pitches'], 'pa': g['pa_ended'],
                           'ranks': g.get('percentiles', {})} for g in data['groups']]
                if expected_samples is not None:
                    expected = expected_samples.get((pid, scope), {}).get('ranks', {})
                    if actual != expected:
                        raise ValueError(f'Analysis overview rank routing mismatch: {pid} {params}')
                    for group in groups:
                        family = scope_key(filters, side, family=group['key'])
                        expected = (expected_samples.get((pid, family), {}).get('table_ranks', {})
                                    if data['group_by'] == 'families' else {})
                        if group['ranks'] != expected:
                            raise ValueError(f'Analysis family rank routing mismatch: {pid} {params}')
                result.append({'pid': pid, 'filters': params, 'pitches': data['selected_pitches'],
                               'pa': data['stats']['counts']['pa'], 'ranks': actual,
                               'groups': groups})
        db.session.remove()
    return result
