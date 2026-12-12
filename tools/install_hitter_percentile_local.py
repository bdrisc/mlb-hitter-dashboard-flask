"""Install only the reviewed hitter percentile changes into the separate local app.

Never initialize Git in the local app, copy the public DB, touch .env, or
overwrite a conflicting local edit. Verify actual analysis parity and roll back
the affected text/reference files if verification fails.
"""
from argparse import ArgumentParser
from datetime import datetime
from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile

from app.services.performance_percentiles import reference_path, load_reference
from app.services.public_snapshot import sha256, verified_manifest
from tools.build_hitter_performance_percentiles import closed_source, source_app
from tools.hitter_percentile_probe import collect

ROOT = Path(__file__).resolve().parents[1]
BASE = 'e770361861f491d809de7e43108369071b361351'
RUNTIME = (
    'app/services/phase3_analysis.py',
    'app/blueprints/api.py',
    'app/blueprints/video_api.py',
    'app/static/hitter_phase3.js',
    'app/static/hitter_report_compact.css',
    'app/services/phase2_queries.py',
    'app/services/performance_percentiles.py',
)
NEW = 'app/services/performance_percentiles.py'


def normalized(data):
    return data.replace(b'\r\n', b'\n')


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args])


def prepare(local, scratch):
    changes = {}
    merged = []
    for rel in RUNTIME:
        target = local / rel
        incoming = normalized((ROOT / rel).read_bytes())
        old = normalized(target.read_bytes()) if target.is_file() else None
        if old == incoming:
            continue
        if rel == NEW:
            if old is not None:
                raise ValueError(f'Unexpected existing file: {rel}')
            changes[rel] = incoming
            continue
        if old is None:
            raise ValueError(f'Missing existing runtime file: {rel}')
        base = normalized(git('show', f'{BASE}:{rel}'))
        if old == base:
            changes[rel] = incoming
            continue
        for name, data in (('local', old), ('base', base), ('new', incoming)):
            (scratch / name).write_bytes(data)
        proc = subprocess.run(
            ['git', 'merge-file', '-p', str(scratch / 'local'),
             str(scratch / 'base'), str(scratch / 'new')],
            capture_output=True,
        )
        if proc.returncode != 0:
            raise ValueError(f'Local source conflict: {rel}; no files changed')
        changes[rel] = proc.stdout
        merged.append(rel)
    for season in (2025, 2026):
        path = reference_path(season)
        rel = path.relative_to(ROOT).as_posix()
        changes[rel] = path.read_bytes()
    return changes, merged


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument('--local', type=Path, required=True)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--report', type=Path, required=True)
    args = p.parse_args()
    local = args.local.resolve(strict=True)
    source = closed_source(args.source)
    source_hash = sha256(source)
    if local == ROOT or local not in source.parents:
        raise ValueError('Expected a separate full local hitter app and its database')
    report = json.loads(args.report.read_text(encoding='utf-8'))
    if (report.get('status') != 'PASS' or report.get('differences')
            or report.get('hitters') != 100 or not report.get('actual_analysis_comparisons')):
        raise ValueError('Successful public/local parity report required')
    for season in (2025, 2026):
        ref = load_reference(season)
        if ref is None or ref.get('source_sha256') != source_hash:
            raise ValueError(f'Missing or mismatched {season} reference')
    _, manifest = verified_manifest(ROOT / 'public_release_verified')
    ids = [x['mlbam_id'] for x in manifest['cohort']]
    with tempfile.TemporaryDirectory() as temp:
        scratch = Path(temp)
        changes, merged = prepare(local, scratch)
        expected = collect(source_app(source), ids)
        backup = local / 'outputs' / ('percentile_backup_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
        originals = {}
        for rel in changes:
            target = local / rel
            originals[rel] = target.read_bytes() if target.exists() else None
            if target.exists():
                saved = backup / rel
                saved.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, saved)
        try:
            for rel, data in changes.items():
                target = local / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            # Launch the local app in a fresh process, using its own code and
            # the explicit read-only full source; do not import staging app.
            script = """
import importlib.util, json, sys
from pathlib import Path
from app import create_app
spec = importlib.util.spec_from_file_location('percentile_probe', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
source = Path(sys.argv[2])
uri = 'sqlite:///' + source.as_uri() + '?mode=ro&immutable=1&uri=true'
app = create_app({'APP_ENV':'development','PUBLIC_HITTER_SNAPSHOT_DIR':'',
                  'SQLALCHEMY_DATABASE_URI':uri})
result = module.collect(app, json.loads(sys.argv[3]))
Path(sys.argv[4]).write_text(json.dumps(result), encoding='utf-8')
"""
            actual_path = scratch / 'local_probe.json'
            subprocess.run(
                [sys.executable, '-c', script, str(ROOT / 'tools/hitter_percentile_probe.py'),
                 str(source), json.dumps(ids), str(actual_path)],
                cwd=local, check=True,
            )
            actual = json.loads(actual_path.read_text(encoding='utf-8'))
            if actual != expected or sha256(closed_source(source)) != source_hash:
                raise ValueError('Local application parity or source integrity failed')
        except BaseException:
            for rel, data in originals.items():
                target = local / rel
                if data is None:
                    target.unlink(missing_ok=True)
                else:
                    target.write_bytes(data)
            raise
    print(json.dumps({'status': 'PASS', 'installed_files': sorted(changes),
                      'nonconflicting_local_merges': merged,
                      'local_analysis_comparisons': len(expected),
                      'source_database_unchanged': True,
                      'backup_directory': str(backup)}, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
