"""Read-only all-player public/local audit on the sealed 2026 public SQLite snapshot."""
from argparse import ArgumentParser
from pathlib import Path
import json

from app import create_app
from app.extensions import db
from app.models import Player
from app.services.performance_percentiles import load_reference, metric_values, ranks
from app.services.phase2_queries import analysis_rows
from app.services.public_snapshot import sha256, verified_manifest
from tools.build_hitter_performance_percentiles import closed_source, sample_stats, source_app
from tools.hitter_percentile_probe import collect


def snapshot(app, expected, reference, label):
    result = {}
    with app.app_context():
        for i, pid in enumerate(sorted(expected), 1):
            player = db.session.get(Player, pid)
            if player is None:
                raise ValueError(f'{label}: missing hitter {pid}')
            rows = analysis_rows(pid, 2026)
            if len(rows) != expected[pid]:
                raise ValueError(f'{label}: pitch count mismatch for {pid}')
            stats, _ = sample_stats(rows, player.bats, 2026, pid)
            for scope, sample in stats.items():
                item = {
                    'pitches': sample['counts']['pitches'],
                    'pa': sample['counts']['pa'],
                    'values': metric_values(sample, scope),
                    'ranks': ranks(reference, pid, scope, sample),
                }
                if '|family:' in scope:
                    item['table_values'] = metric_values(sample, scope, table=True)
                    item['table_ranks'] = ranks(reference, pid, scope, sample, table=True)
                result[(pid, scope)] = item
            if not result[(pid, 'overall')]['ranks']:
                raise ValueError(f'{label}: no overall rank for {pid}')
            if i % 20 == 0:
                print(f'{label}: {i}/{len(expected)} hitters', flush=True)
        db.session.remove()
        db.engine.dispose()
    return result


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=Path('instance/hitter_dashboard.sqlite3'))
    p.add_argument('--public', type=Path, default=Path('public_release_verified'))
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    source = closed_source(args.source)
    folder, manifest = verified_manifest(args.public)
    public_path = folder / 'hitter_demo.sqlite3'
    if source == public_path:
        raise ValueError('Local source cannot be the public subset')
    expected = {p['mlbam_id']: p['pitch_rows'] for p in manifest['cohort']}
    if len(expected) != 100 or sum(expected.values()) != 251705:
        raise ValueError('Unexpected public cohort')
    local_hash = sha256(source)
    public_hash = sha256(public_path)
    reference = load_reference(2026)
    if reference is None or reference.get('source_sha256') != local_hash:
        raise ValueError('Missing reference or mismatched full-league source')
    local = source_app(source)
    public = create_app({'APP_ENV': 'development', 'PUBLIC_HITTER_SNAPSHOT_DIR': str(folder)})
    print('Auditing local cohort...', flush=True)
    left = snapshot(local, expected, reference, 'local')
    print('Auditing public cohort...', flush=True)
    right = snapshot(public, expected, reference, 'public')
    differences = []
    for pid, scope in sorted(left.keys() | right.keys()):
        if left.get((pid, scope)) != right.get((pid, scope)):
            differences.append({'mlbam_id': pid, 'scope': scope})
    print('Checking actual analysis responses for representative hitters...', flush=True)
    local_probe = collect(local, list(expected), left)
    public_probe = collect(public, list(expected), right)
    if local_probe != public_probe:
        differences.append({'scope': 'actual_analysis_response'})
    if sha256(closed_source(source)) != local_hash or sha256(public_path) != public_hash:
        raise ValueError('Source file changed during audit')
    report = {'status': 'FAIL' if differences else 'PASS', 'hitters': len(expected),
              'hitter_scope_comparisons': len(left),
              'actual_analysis_comparisons': len(local_probe),
              'overview_rank_comparisons': sum(len(r['ranks']) for r in left.values()),
              'table_rank_comparisons': sum(len(r.get('table_ranks', {})) for r in left.values()),
              'differences': differences}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({**report, 'differences': len(differences)}, indent=2))
    return int(bool(differences))


if __name__ == '__main__':
    raise SystemExit(main())
