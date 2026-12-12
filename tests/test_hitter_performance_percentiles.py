from app.services.phase3_analysis import validate_filters, _selected
from app.services.performance_percentiles import (
    HIGH, LOW, TABLE_KEYS, full_threshold, metric_values, observed_batting_side,
    percentile, qualification_base, ranks,
    scope_key, split_threshold,
)
from tools.build_hitter_performance_percentiles import scope_samples


def test_scope_and_threshold():
    assert full_threshold(162) == 357
    assert full_threshold(161) == 355
    assert split_threshold(357, 25, 100) == 90
    assert split_threshold(357, 1, 100) == 30
    assert split_threshold(355, 50, 100) == 178
    assert scope_key(validate_filters(season=2026), 'S') == 'overall'
    assert scope_key(validate_filters(season=2026, pitcher_hand='L'), 'R') == 'match:R:L'
    assert scope_key(validate_filters(season=2026, pitcher_hand='L'), 'S') is None
    assert scope_key(validate_filters(season=2026, pitcher_hand='L')) is None
    assert scope_key(validate_filters(season=2026, batter_side='R'), 'S') == 'side:R'
    assert scope_key(validate_filters(season=2026, pitcher_hand='L', batter_side='R'),
                     'S') == 'match:R:L'
    assert scope_key(validate_filters(season=2026, count_group='ahead'), 'R') == 'count:ahead'
    assert scope_key(validate_filters(season=2026, count='0-0'), 'R') is None
    assert scope_key(validate_filters(season=2026, home_away='away'), 'R') == 'venue:away'
    assert scope_key(validate_filters(season=2026, pitcher_hand='L', home_away='home'), 'R') is None
    assert scope_key(validate_filters(season=2026, bucket='Fastballs'), 'L') == 'overall|family:Fastballs'
    assert scope_key(validate_filters(season=2026, group_by='types', bucket='FF'), 'R') is None
    assert scope_key(validate_filters(season=2026, zones='1'), 'R') is None


def test_metric_directions_and_exclusions():
    assert len(HIGH | LOW) == 23 and not HIGH & LOW
    assert TABLE_KEYS == {'xwoba', 'chase_pct', 'whiff_pct', 'hard_hit_pct', 'barrel_pct', 'avg_ev'}
    assert not {'pa', 'avg', 'slg', 'swing_pct'} & (HIGH | LOW | TABLE_KEYS)
    assert not {'avg_la', 'fast_swing_pct', 'avg_swing_length', 'decision_plus',
                'respected_plus'} & (HIGH | LOW)
    values = list(range(20))
    assert percentile(values, 10) == 52.5
    assert percentile(values, 10, lower=True) == 47.5
    assert percentile([0] * 30, 0) is None
    assert percentile([1, 2], 2) is None


def test_metric_source_and_sample_gates():
    measure = {'value': .3, 'status': 'ok', 'denominator': 100}
    stats = {'counts': {'pitches': 2000, 'pa': 600, 'ab': 500},
             'traditional': {'woba_fg_weights': measure, 'avg': measure},
             'expected': {'xwoba': measure},
             'discipline': {'chase_pct': {**measure, 'denominator': 19}}}
    assert metric_values(stats, 'overall') == {'woba_fg_weights': .3}
    stats['expected']['xwoba'] = {**measure, 'source': 'published_baseball_savant',
                                  'source_pa': 600, 'denominator': None}
    assert metric_values(stats, 'overall')['xwoba'] == .3
    ref = {'cohorts': {'overall': {'members': {'1': [2000, 600, 357, 162]},
                                    'metrics': {'woba_fg_weights': [i/100 for i in range(40)]}}}}
    assert ranks(ref, 1, 'overall', stats)['woba_fg_weights']['peer_count'] == 40
    assert ranks(ref, 2, 'overall', stats) == {}
    stats['traditional']['woba_fg_weights'] = {**measure, 'value': .301}
    assert ranks(ref, 1, 'overall', stats) == {}
    stats['traditional']['woba_fg_weights'] = measure
    stats['counts']['pitches'] = 1999
    assert ranks(ref, 1, 'overall', stats) == {}


def test_builder_scopes_match_filter_contract():
    rows = [{'balls': b, 'strikes': s, 'batter_side': side,
             'pitcher_throws': hand, 'inning_half': half, 'pitch_type': pitch}
            for b in range(4) for s in range(3) for side in 'LR' for hand in 'LR'
            for half in ('Top', 'Bot') for pitch in ('FF', 'SL', 'CH')]
    scopes = scope_samples(rows)
    for params in ({}, {'count_group': 'ahead'}, {'count_group': 'behind'},
                   {'count_group': 'even'}, {'count_group': 'two_strikes'},
                   {'batter_side': 'L'},
                   {'pitcher_hand': 'L', 'batter_side': 'R'}, {'home_away': 'home'}):
        filters = validate_filters(season=2026, **params)
        key = scope_key(filters, 'S')
        expected = [r for r in rows if _selected(r, filters)]
        assert len(scopes[key]) == len(expected)
        assert len(scopes[key+'|family:Fastballs']) == sum(r['pitch_type']=='FF' for r in expected)



def test_family_table_and_overview_use_distinct_whitelists():
    from app.services.performance_percentiles import attach_percentiles
    from unittest.mock import patch
    measure = {'value': .3, 'status': 'ok', 'denominator': 100}
    stats = {'counts': {'pitches': 1000, 'pa': 200, 'ab': 180},
             'traditional': {'avg': measure, 'slg': measure, 'woba_fg_weights': measure},
             'discipline': {'swing_pct': measure, 'chase_pct': measure}}
    scope = 'overall|family:Fastballs'
    distributions = {key: [i / 100 for i in range(40)] for key in
                     ('avg', 'slg', 'woba_fg_weights', 'swing_pct', 'chase_pct')}
    ref = {'cohorts': {scope: {'members': {'1': [1000, 200, 100]},
                               'metrics': distributions}}}
    result = {'season': 2026, 'filters': validate_filters(season=2026, bucket='Fastballs'),
              'group_by': 'families', 'stats': stats,
              'groups': [{'key': 'Fastballs', 'pitches': 1000, 'pa_ended': 200,
                          'traditional': stats['traditional'], 'discipline': stats['discipline']}]}
    with patch('app.services.performance_percentiles.load_reference', return_value=ref):
        attach_percentiles(result, 1, 'R')
    assert set(result['percentiles']) == {'woba_fg_weights', 'chase_pct'}
    assert set(result['groups'][0]['percentiles']) == {'chase_pct'}



def test_observed_hand_matchups_include_switch_hitters_without_mixing_sides():
    rows = [
        {'pitcher_throws': 'L', 'batter_side': 'R'},
        {'pitcher_throws': 'R', 'batter_side': 'L'},
    ]
    for pitcher, batter in (('L', 'R'), ('R', 'L')):
        filters = validate_filters(season=2026, pitcher_hand=pitcher)
        side = observed_batting_side(rows, filters)
        assert side == batter
        scope = scope_key(filters, side)
        assert scope == f'match:{batter}:{pitcher}'
        assert qualification_base(scope) == f'side:{batter}'
        assert qualification_base(scope + '|family:Fastballs') == f'side:{batter}'
        assert scope_key(filters, side, family='Fastballs') == scope + '|family:Fastballs'
    filters = validate_filters(season=2026, pitcher_hand='L')
    mixed = rows + [{'pitcher_throws': 'L', 'batter_side': 'L'}]
    assert observed_batting_side(mixed, filters) is None
    assert scope_key(filters, observed_batting_side(mixed, filters)) is None
    assert scope_key(validate_filters(season=2026, pitcher_hand='L', batter_side='R')) == 'match:R:L'
    assert qualification_base('side:L') == 'overall'
    assert qualification_base('count:ahead|family:Offspeed') == 'overall'



def test_count_groups_preserve_full_counts_only_in_two_strikes():
    from app.services.phase3_analysis import COUNT_GROUPS
    assert '3-2' in COUNT_GROUPS['two_strikes'].split(',')
    assert all('3-2' not in COUNT_GROUPS[g].split(',') for g in ('ahead', 'behind', 'even'))
    counts = {f'{b}-{s}': 10 for b in range(4) for s in range(3)}
    assert sum(counts[c] for g in ('ahead', 'behind', 'even')
               for c in COUNT_GROUPS[g].split(',')) + counts['3-2'] == sum(counts.values())



def test_missing_inning_preserves_original_venue_filter_and_schedule():
    from tools.build_hitter_performance_percentiles import qualification_schedule
    from app.services.hitter_stats import compute
    teams = {'BAL': 161, 'NYY': 161, 'BOS': 162}
    known = {'game_pk': 1, 'at_bat_number': 1, 'home_team': 'BAL',
             'away_team': 'BOS', 'inning_half': 'Bot', 'pitch_type': 'FF',
             'pitcher_throws': 'R', 'batter_side': 'L', 'balls': 0, 'strikes': 0,
             'description': 'called_strike'}
    missing = {**known, 'inning_half': None, 'description': 'automatic_ball',
               'events': 'walk', 'balls': 3, 'strikes': 1}
    assert qualification_schedule([known, missing], teams) == (161, 1, False)
    samples = scope_samples([known, missing])
    assert len(samples['overall']) == 2
    assert len(samples['venue:home']) == 1
    assert 'venue:away' not in samples
    assert compute(samples['overall'], season=2026)['counts']['pa'] == 1
    assert compute(samples['venue:home'], season=2026)['counts']['pa'] == 0
    assert compute(samples['count:ahead'], season=2026)['counts']['pa'] == 1
    assert compute(samples['match:L:R'], season=2026)['counts']['pa'] == 1
    # Unknown venue in a different game with no same-game evidence:
    # use the conservative cutoff without inventing a batting team.
    assert qualification_schedule([known, {**missing, 'game_pk': 2}], teams) == (162, 1, True)
    assert qualification_schedule([{**missing, 'away_team': 'NYY'}], teams) == (161, 1, False)
    assert qualification_schedule([{**missing, 'away_team': 'BOS'}], teams) == (162, 1, True)


def test_sealed_public_source_missing_venue_regression():
    """Exercise real source rows, not only idealized synthetic fixtures."""
    from pathlib import Path
    from collections import Counter
    from sqlalchemy import select
    from app import create_app
    from app.extensions import db
    from app.models import Game, Pitch
    from app.services.phase2_queries import analysis_rows
    from tools.build_hitter_performance_percentiles import qualification_schedule, sample_stats

    folder = Path(__file__).resolve().parents[1] / 'public_release_verified'
    app = create_app({'APP_ENV': 'development', 'PUBLIC_HITTER_SNAPSHOT_DIR': str(folder)})
    with app.app_context():
        teams = Counter()
        for home, away in db.session.execute(select(Game.home_team, Game.away_team)):
            teams.update((home, away))
        assert len(teams) == 30 and all(n in (161, 162) for n in teams.values())
        pid = db.session.scalar(select(Pitch.batter_id).where(
            Pitch.inning_half.is_(None), Pitch.events.is_not(None)
        ).order_by(Pitch.batter_id).limit(1))
        assert pid is not None
        rows = analysis_rows(pid, 2026)
        schedule, missing, _ = qualification_schedule(rows, teams)
        assert schedule in (161, 162) and missing > 0
        stats, physical_pa = sample_stats(rows, 2026, pid)
        from app.services.phase3_analysis import _teams
        from app.services.hitter_stats import OFFICIAL_PA_EVENTS
        missing_pa = sum(_teams(r)[0] is None and
                         (r.get('events') or '').lower() in OFFICIAL_PA_EVENTS for r in rows)
        observed_pa = sum(stats.get('venue:' + v, {}).get('counts', {}).get('pa', 0)
                          for v in ('home', 'away'))
        assert observed_pa + missing_pa == physical_pa
        db.session.remove()
        db.engine.dispose()
