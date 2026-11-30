"""Create an isolated SQLite backup and verify it against the Phase 8 baseline."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
POLISH = {
    'app/static/styles.css': '0b871a0970e377dfd8984808779a6816d019751f17dd6b7f5af74ce2e53469ff',
    'app/static/hitter_phase4_visuals.js': 'b2cd6a569c4239d1269d69e5f1010659e48c379bd46ffc7480395b0daa03fdfa',
}


def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)


def schema(conn):
    return conn.execute('SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name').fetchall()


def backup_sqlite(source, target):
    source, target = Path(source).resolve(strict=True), Path(target).resolve()
    if not source.is_file() or source == target:
        raise ValueError('Source must be a file and destination must be separate.')
    # Exclusive create: never overwrite even an existing empty destination.
    with target.open('xb'):
        pass
    with closing(readonly(source)) as src, closing(sqlite3.connect(str(target))) as dst:
        src.backup(dst)
        schema_match = schema(src) == schema(dst)
    with closing(readonly(target)) as restored:
        integrity = [r[0] for r in restored.execute('PRAGMA integrity_check')]
        fk_violations = sum(1 for _ in restored.execute('PRAGMA foreign_key_check'))
    return {'schema_match': schema_match, 'integrity_check': integrity,
            'foreign_key_violations': fk_violations, 'backup_bytes': target.stat().st_size}


def configured_source():
    from app import create_app
    from app.extensions import db
    with create_app().app_context():
        engine = db.engine
        url = engine.url
        if engine.dialect.name != 'sqlite' or not url.database or url.database == ':memory:' or url.query:
            raise ValueError('This rehearsal requires a normal local file-backed SQLite database; no remote connection allowed.')
        return Path(url.database).resolve(strict=True)


def run_module(name, args, env):
    print(f'Running {name} against isolated copy...', flush=True)
    return subprocess.run([sys.executable, '-m', name, *map(str, args)], cwd=ROOT, env=env).returncode


def main():
    from tools.phase8_fingerprint import compare
    from sqlalchemy.engine import URL
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, default=ROOT / 'phase8_local_fingerprint.json')
    parser.add_argument('--output', type=Path, default=ROOT / 'phase8_sqlite_rehearsal.json')
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text(encoding='utf-8'))
    if baseline.get('schema_version') != 1 or baseline.get('dialect') != 'sqlite':
        raise ValueError('Expected the existing Phase 8 SQLite fingerprint baseline.')
    source = configured_source()
    parent = ROOT / 'instance' / 'phase8_rehearsal'
    parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='restore-', dir=parent)).resolve()
    target = work / 'hitter_dashboard_restored.sqlite3'
    print('Creating independent SQLite backup (original opened read-only)...', flush=True)
    check = backup_sqlite(source, target)
    report = {'status': 'PHASE8_SQLITE_REHEARSAL_FAIL', 'backup': check,
              'restored_database': str(target.relative_to(ROOT)),
              'current_frontend_sha256': {p: hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in POLISH if (ROOT/p).is_file()},
              'scope': 'Local SQLite backup/restore; same application and research assets; no PostgreSQL or public deployment.'}
    if check['schema_match'] and check['integrity_check'] == ['ok'] and check['foreign_key_violations'] == 0:
        env = os.environ.copy()
        env['DATABASE_URL'] = URL.create('sqlite', database=target.as_posix()).render_as_string(hide_password=False)
        env['APP_ENV'] = 'development'
        fp = work / 'restored_fingerprint.json'
        if run_module('tools.phase8_fingerprint', ['--output', fp], env) == 0:
            restored = json.loads(fp.read_text(encoding='utf-8'))
            report['parity'] = compare(baseline, restored)
            report['schema_inventory_match'] = baseline['schema_inventory'] == restored['schema_inventory']
            if report['parity']['status'] == 'PHASE8_FINGERPRINT_MATCH' and report['schema_inventory_match']:
                api = work / 'restored_api_sample.json'
                code = run_module('tools.audit_phase8_local', ['--output', api], env)
                if api.is_file():
                    a = json.loads(api.read_text(encoding='utf-8'))
                    report['restored_api'] = {k: a.get(k) for k in ('status','database_dialect','profiles_checked','filter_cases','checks','failure_count')}
                    if code == 0 and a.get('status') == 'PHASE8_LOCAL_API_PASS' and a.get('database_dialect') == 'sqlite':
                        report['status'] = 'PHASE8_SQLITE_REHEARSAL_PASS'
    args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, indent=2))
    return int(report['status'] != 'PHASE8_SQLITE_REHEARSAL_PASS')


if __name__ == '__main__':
    raise SystemExit(main())
