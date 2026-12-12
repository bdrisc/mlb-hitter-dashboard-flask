"""Read-only full-league reference builder for the audited hitter SQLite database."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
import json

from sqlalchemy import func, select

from app import create_app
from app.extensions import db
from app.models import Game, HitterSeason, Pitch, Player
from app.services.competitive_swings import annotate_competitive
from app.services.hitter_stats import OFFICIAL_PA_EVENTS, compute
from app.services.performance_percentiles import (
    BASE_SCOPES, COVERAGE, FAMILIES, HIGH, LOW, METRICS, SCOPES, SCHEMA, QUALIFICATION,
    full_threshold, metric_values, qualification_base, reference_path, split_threshold, validate_reference,
)
from app.services.phase2_queries import analysis_rows, fetch_scoring_row
from app.services.phase3_analysis import COUNT_GROUPS, _teams, bucket_key
from app.services.public_snapshot import read_only_url, sha256
from app.services.savant_bat_tracking import published_tracking
from app.services.savant_expected import apply_published_expected
from app.services.traditional_scoring import apply_full_season_credit


def source_app(path):
    return create_app({
        'APP_ENV': 'development',
        'PUBLIC_HITTER_SNAPSHOT_DIR': '',
        'SQLALCHEMY_DATABASE_URI': read_only_url(path),
    })


def closed_source(path):
    path = Path(path).resolve(strict=True)
    for suffix in ('-wal', '-journal'):
        if Path(str(path) + suffix).exists():
            raise ValueError('Close the local SQLite writer before building references')
    return path


def scope_samples(rows):
    # Competitive swings are qualified once on the complete hitter-season.
    samples = defaultdict(list)
    for row in annotate_competitive(rows):
        scopes = ['overall']
        hand, side = row.get('pitcher_throws'), row.get('batter_side')
        if side in ('L', 'R'):
            scopes.append(f'side:{side}')
            if hand in ('L', 'R'):
                scopes.append(f'match:{side}:{hand}')
        count = f"{row.get('balls')}-{row.get('strikes')}"
        for group, counts in COUNT_GROUPS.items():
            if count in counts.split(','):
                scopes.append(f'count:{group}')
        venue, _, _ = _teams(row)
        if venue in ('home', 'away'):
            scopes.append(f'venue:{venue}')
        family = bucket_key(row, 'families')
        for scope in scopes:
            samples[scope].append(row)
            if family in FAMILIES:
                samples[f'{scope}|family:{family}'].append(row)
    return samples


def sample_stats(rows, season, pid):
    samples = scope_samples(rows)
    stats = {}
    cache = {}
    for scope, sample in samples.items():
        # Fixed batting-side hitters often have identical hand/matchup samples.
        # Reuse computation only for the exact same ordered physical rows.
        identity = tuple(id(row) for row in sample)
        if identity not in cache:
            cache[identity] = compute(sample, season=season)
        stats[scope] = cache[identity]
    # Only the overall copy receives published/official scoring overlays.
    overall = deepcopy(stats['overall'])
    stats['overall'] = overall
    physical_pa = overall['counts']['pa']
    # Exactly the same season-only overlays as the dashboard.
    apply_full_season_credit(overall, rows, season, pid, fetch_scoring_row)
    apply_published_expected(overall, pid, season)
    overall['published_bat_tracking'] = published_tracking(pid, season, is_full_season=True)
    return stats, physical_pa


def season_inventory(season):
    games = db.session.execute(select(Game.home_team, Game.away_team, Game.game_type)
                               .where(Game.season == season)).all()
    players = db.session.execute(select(HitterSeason.mlb_id, Player.bats)
                                 .join(Player, Player.mlb_id == HitterSeason.mlb_id)
                                 .where(HitterSeason.season == season)
                                 .order_by(HitterSeason.mlb_id)).all()
    pitch_rows = db.session.scalar(select(func.count(Pitch.pitch_id))
                                   .join(Game, Game.game_pk == Pitch.game_pk)
                                   .where(Game.season == season))
    if (len(games), len(players), pitch_rows) != COVERAGE[season]:
        raise ValueError(f'Unexpected full-league inventory for {season}')
    teams = Counter()
    for home, away, kind in games:
        if kind != 'R' or not home or not away or home == away:
            raise ValueError('Expected regular-season games with valid teams')
        teams.update((home, away))
    if len(teams) != 30 or any(n not in (161, 162) for n in teams.values()):
        raise ValueError('Invalid team schedule inventory')
    return players, teams


def qualification_schedule(rows, teams):
    """Find the longest supported club schedule without filling raw venue data.

    A missing inning half does not make the game or its two teams unknown.
    Use an identified batting club from the same PA/game when available.
    If neither exists, keep both possible clubs and use the longer schedule;
    record when that conservative choice changes the player's cutoff.
    """
    known = set()
    by_game = defaultdict(set)
    by_pa = defaultdict(set)
    missing = []
    for row in rows:
        home = str(row.get('home_team') or '').upper()
        away = str(row.get('away_team') or '').upper()
        if home == away or home not in teams or away not in teams:
            raise ValueError('Invalid clubs in source pitch game')
        _, club, _ = _teams(row)
        game = row['game_pk']
        pa = (game, row['at_bat_number'])
        if club is None:
            missing.append((game, pa, {home, away}))
        elif club in (home, away):
            known.add(club)
            by_game[game].add(club)
            by_pa[pa].add(club)
        else:
            raise ValueError('Unrecognized batting club')
    supported = set(known)
    unresolved = set()
    for game, pa, candidates in missing:
        evidence = by_pa.get(pa) or by_game.get(game)
        if evidence:
            if not evidence.issubset(candidates):
                raise ValueError('Contradictory batting club evidence')
            supported.update(evidence)
        else:
            unresolved.update(candidates)
    possible = supported | unresolved
    if not possible:
        raise ValueError('No team schedule evidence')
    maximum = max(teams[club] for club in possible)
    conservative = bool(unresolved and (
        not supported or maximum > max(teams[club] for club in supported)
    ) and len({teams[club] for club in possible}) > 1)
    return maximum, len(missing), conservative


def build_season(season, source_hash):
    players, teams = season_inventory(season)
    inventory = defaultdict(list)
    scope_pa = Counter()
    count_pa = Counter({f'{b}-{s}': 0 for b in range(4) for s in range(3)})
    total_physical_pa = 0
    venue_missing_rows = venue_missing_pa = conservative_hitters = 0
    counted = 0
    for i, (pid, _) in enumerate(players, 1):
        rows = analysis_rows(pid, season)
        if not rows:
            continue
        counted += len(rows)
        # Schedule evidence is independent of venue eligibility. Never
        # assign missing innings to the home/away samples.
        team_games, missing_rows, conservative = qualification_schedule(rows, teams)
        venue_missing_rows += missing_rows
        conservative_hitters += int(conservative)
        venue_missing_pa += sum(
            _teams(r)[0] is None and (r.get('events') or '').lower() in OFFICIAL_PA_EVENTS
            for r in rows
        )
        stats, physical_pa = sample_stats(rows, season, pid)
        total_physical_pa += physical_pa
        count_pa.update(f"{r.get('balls')}-{r.get('strikes')}" for r in rows
                        if (r.get('events') or '').lower() in OFFICIAL_PA_EVENTS)
        if stats['overall']['counts']['pitches'] != len(rows):
            raise ValueError(f'Physical pitch mismatch for {pid}')
        for scope, sample in stats.items():
            counts = sample['counts']
            pa = counts['pa']
            scope_pa[scope] += pa
            values = metric_values(sample, scope)
            if '|family:' in scope:
                values.update(metric_values(sample, scope, table=True))
            inventory[scope].append((pid, counts['pitches'], pa, team_games, values))
        if i % 50 == 0 or i == len(players):
            print(f'{season}: {i}/{len(players)} hitter seasons processed', flush=True)
    if counted != COVERAGE[season][2]:
        raise ValueError('Pitch rows did not reconcile to the full-league inventory')
    cohorts = {}
    for scope in sorted(SCOPES):
        # The denominator includes the ENTIRE applicable league population,
        # including hitters with zero selected PA, not just split participants.
        numerator = scope_pa[scope]
        base = qualification_base(scope)
        denominator = (numerator if scope == 'overall' else
                       total_physical_pa if base == 'overall' else scope_pa[base])
        if not 0 < numerator <= denominator:
            raise ValueError(f'Invalid league PA share for {scope}')
        members = {}
        keys = METRICS if '|family:' in scope else HIGH | LOW
        distributions = {key: [] for key in sorted(keys)}
        for pid, pitches, pa, team_games, values in inventory[scope]:
            full_min = full_threshold(team_games)
            threshold = full_min if scope == 'overall' else split_threshold(
                full_min, numerator, denominator
            )
            if pa < threshold:
                continue
            members[str(pid)] = [pitches, pa, threshold, team_games]
            for key, value in values.items():
                distributions[key].append(value)
        cohorts[scope] = {'pa_share': [numerator, denominator], 'members': members,
                          'metrics': {k: sorted(v) for k, v in distributions.items()}}
    data = {'schema': SCHEMA, 'qualification': QUALIFICATION, 'season': season,
            'coverage': list(COVERAGE[season]), 'physical_pa': total_physical_pa,
            'count_pa': dict(count_pa),
            'venue_missing': {'pitch_rows': venue_missing_rows, 'pa': venue_missing_pa},
            'schedule_audit': {'unknown_team_rows': venue_missing_rows,
                               'conservative_hitters': conservative_hitters},
            'source_sha256': source_hash, 'cohorts': cohorts}
    validate_reference(data, season)
    if not all(len(cohorts['overall']['metrics'][k]) >= 20 for k in HIGH | LOW):
        raise ValueError('Incomplete overall metric coverage')
    return data


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=Path('instance/hitter_dashboard.sqlite3'))
    p.add_argument('--season', type=int, choices=(2025, 2026), action='append')
    args = p.parse_args()
    source = closed_source(args.source)
    before = sha256(source)
    app = source_app(source)
    with app.app_context():
        results = [build_season(season, before) for season in (args.season or (2025, 2026))]
        db.session.remove()
        db.engine.dispose()
    if sha256(closed_source(source)) != before:
        raise ValueError('Source database changed; discard all results')
    for result in results:
        season = result['season']
        path = reference_path(season)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(result, separators=(',', ':'), allow_nan=False) + '\n',
                             encoding='utf-8')
        temporary.replace(path)
        counts = {s: len(c['members']) for s, c in result['cohorts'].items()}
        print(json.dumps({'status': 'PASS', 'season': season,
                          'coverage': result['coverage'], 'scopes': len(counts),
                          'overall_qualified': counts['overall'],
                          'base_cohorts': {s: counts[s] for s in BASE_SCOPES},
                          'qualification': QUALIFICATION,
                          'venue_missing': result['venue_missing'],
                          'schedule_audit': result['schedule_audit'],
                          'cutoffs_162': {s: (full_threshold(162) if s == 'overall' else
                                              split_threshold(full_threshold(162), *c['pa_share']))
                                          for s, c in result['cohorts'].items()},
                          'metric_observations': sum(len(v) for c in result['cohorts'].values()
                                                     for v in c['metrics'].values()),
                          'sha256': sha256(path), 'output': str(path)}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
