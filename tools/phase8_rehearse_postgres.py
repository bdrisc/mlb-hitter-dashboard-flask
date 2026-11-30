"""Copy the certified local SQLite restore into a disposable loopback PostgreSQL container.
Never uses the configured database URL as a transfer destination. No public services.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
TABLES = ('players', 'games', 'pitches', 'hitter_seasons', 'fangraphs_season_snapshots', 'ingestion_runs')


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def local_endpoint(value):
    return value.startswith(('npipe://', 'unix://'))


def parse_port(value):
    lines = value.strip().splitlines()
    if len(lines) != 1 or not lines[0].startswith('127.0.0.1:'):
        raise ValueError('Docker did not publish exclusively on loopback')
    port = int(lines[0].rsplit(':', 1)[1])
    if not 1 <= port <= 65535:
        raise ValueError('Invalid Docker port')
    return port


def certified_source(report, root=ROOT):
    if report.get('status') != 'PHASE8_SQLITE_REHEARSAL_PASS' or report.get('parity', {}).get('status') != 'PHASE8_FINGERPRINT_MATCH':
        raise ValueError('Need the successful Phase 8 SQLite rehearsal report')
    root = Path(root).resolve()
    allowed = (root / 'instance' / 'phase8_rehearsal').resolve()
    path = (root / report['restored_database']).resolve(strict=True)
    if allowed not in path.parents or not path.is_file() or path.name != 'hitter_dashboard_restored.sqlite3':
        raise ValueError('Only the previously restored local rehearsal file is allowed')
    return path


def docker(*args, env=None):
    r = subprocess.run(['docker', *args], cwd=ROOT, env=env, capture_output=True, encoding="utf-8", errors="replace", check=False)
    if r.returncode:
        # Do not echo arguments or environment (could contain secrets).
        raise RuntimeError(f'Docker {args[0]} failed (exit {r.returncode}): {r.stderr.strip()[-1000:]}')
    return r.stdout.strip()


def assert_local_docker():
    host = os.environ.get('DOCKER_HOST')
    if host and not local_endpoint(host):
        raise ValueError('Remote DOCKER_HOST refused')
    ctx = docker('context', 'show')
    endpoints = json.loads(docker('context', 'inspect', ctx))
    endpoint = endpoints[0]['Endpoints']['docker']['Host']
    if not local_endpoint(endpoint):
        raise ValueError('Remote Docker context refused')


def transfer(src, target):
    from sqlalchemy import create_engine, inspect, select, text
    from app.extensions import db
    from app import models  # noqa: F401
    # A read-only SQLite connection, not the app's current configuration.
    se = create_engine('sqlite://', creator=lambda: sqlite3.connect(src.as_uri() + '?mode=ro', uri=True))
    te = create_engine(target, hide_parameters=True)
    counts = {}
    try:
        with se.connect() as sc, te.begin() as tc:
            source_tables = set(inspect(sc).get_table_names())
            if not set(TABLES).issubset(source_tables):
                raise ValueError('Restored SQLite schema is missing required tables')
            if inspect(tc).get_table_names():
                raise ValueError('Disposable target is not empty')
            db.metadata.create_all(tc)
            for name in TABLES:
                t = db.metadata.tables[name]
                # SQLAlchemy result processors preserve dates, JSON and booleans;
                # PG type binding is applied on insert. No CSV rounding or casts.
                result = sc.execution_options(stream_results=True).execute(select(t))
                count = 0
                for partition in result.mappings().partitions(2000):
                    tc.execute(t.insert(), [dict(row) for row in partition])
                    count += len(partition)
                counts[name] = count
                print(f'Transferred {name}: {count:,} rows', flush=True)
            # Explicit identity values were inserted into a fresh PostgreSQL schema.
            for name, col in [('players','mlb_id'),('games','game_pk'),('ingestion_runs','id')]:
                # Some PKs are not generated; pg_get_serial_sequence then returns NULL.
                seq = tc.execute(text('SELECT pg_get_serial_sequence(:t, :c)'), {'t':name,'c':col}).scalar()
                if seq:
                    tc.execute(text(f'SELECT setval(CAST(:seq AS regclass), COALESCE(MAX({col}),1), COUNT(*)>0) FROM {name}'), {'seq':seq})
        with te.begin() as tc:
            tc.execute(text('ANALYZE'))
            inspector = inspect(tc)
            checks = {}
            for name in TABLES:
                t = db.metadata.tables[name]
                pk = inspector.get_pk_constraint(name)['constrained_columns']
                indexes = {i['name']: i['column_names'] for i in inspector.get_indexes(name)}
                fks = {(tuple(f['constrained_columns']), f['referred_table'],tuple(f['referred_columns'])) for f in inspector.get_foreign_keys(name)}
                expected_fks = {(tuple(e.parent.name for e in c.elements), c.referred_table.name, tuple(e.column.name for e in c.elements)) for c in t.foreign_key_constraints}
                checks[name] = (pk == [c.name for c in t.primary_key.columns] and all(indexes.get(i.name)==[c.name for c in i.columns] for i in t.indexes) and fks == expected_fks and [c['name'] for c in inspector.get_columns(name)] == [c.name for c in t.columns])
        return counts, checks
    finally:
        se.dispose(); te.dispose()


def run_module(name, args, env):
    return subprocess.run([sys.executable,'-m',name,*map(str,args)], cwd=ROOT, env=env, check=False).returncode


def main():
    from sqlalchemy.engine import URL
    from tools.phase8_fingerprint import compare
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, default=ROOT/'phase8_local_fingerprint.json')
    parser.add_argument('--sqlite-report', type=Path, default=ROOT/'phase8_sqlite_rehearsal.json')
    parser.add_argument('--output', type=Path, default=ROOT/'phase8_postgres_rehearsal.json')
    parser.add_argument('--sample-only', action='store_true', help='Diagnostic only; full is the release rehearsal')
    args=parser.parse_args()
    baseline=read_json(args.baseline)
    if baseline.get('dialect')!='sqlite' or baseline.get('schema_version')!=1:
        raise ValueError('Expected certified SQLite baseline')
    src=certified_source(read_json(args.sqlite_report))
    assert_local_docker()
    parent=ROOT/'instance'/'phase8_rehearsal'; parent.mkdir(exist_ok=True,parents=True)
    work=Path(tempfile.mkdtemp(prefix='postgres-',dir=parent)).resolve()
    name='hitter-phase8-qa-'+uuid.uuid4().hex[:12]
    password=secrets.token_hex(24)
    env=os.environ.copy(); env['POSTGRES_PASSWORD']=password
    report={'status':'PHASE8_POSTGRES_REHEARSAL_FAIL','scope':'Disposable local PostgreSQL 16, schema created from ORM; no production migrations, cloud resources or public parity. Original SQLite untouched.', 'mode':'sample' if args.sample_only else 'all','work_dir':str(work.relative_to(ROOT)), 'cleanup':False}
    cid=None
    try:
        print('Starting isolated PostgreSQL 16 (loopback only)...',flush=True)
        cid=docker('run','-d','--rm','--name',name,'--label','mlb-hitter.phase8=local-rehearsal','-p','127.0.0.1::5432','-e','POSTGRES_DB=hitter_phase8_qa','-e','POSTGRES_USER=hitter_qa','-e','POSTGRES_PASSWORD','-e','POSTGRES_INITDB_ARGS=--locale=C --encoding=UTF8','postgres:16-alpine',env=env)
        port=parse_port(docker('port',cid,'5432/tcp'))
        url=URL.create('postgresql+psycopg',username='hitter_qa',password=password,host='127.0.0.1',port=port,database='hitter_phase8_qa')
        from sqlalchemy import create_engine, text
        probe=create_engine(url,hide_parameters=True,connect_args={'connect_timeout':3})
        try:
            for _ in range(120):
                try:
                    with probe.connect() as c:
                        identity=c.execute(text('SELECT current_database(), current_user, version()')).one()
                    if identity[:2]!=('hitter_phase8_qa','hitter_qa'):raise ValueError('Unexpected DB identity')
                    report['postgres_version']=identity[2];break
                except Exception:
                    time.sleep(1)
            else:raise RuntimeError('Local PostgreSQL did not become ready')
        finally:probe.dispose()
        report['transferred_rows'],report['schema_checks']=transfer(src,url)
        if not all(report['schema_checks'].values()):raise ValueError('Schema checks failed')
        child=os.environ.copy();child['DATABASE_URL']=url.render_as_string(hide_password=False);child['APP_ENV']='development';child['SECRET_KEY']=secrets.token_hex(32)
        fp=work/'postgres_fingerprint.json'
        if run_module('tools.phase8_fingerprint',['--output',fp],child)!=0:raise RuntimeError('Fingerprint subprocess failed')
        observed=read_json(fp)
        if observed['dialect']!='postgresql':raise ValueError('Fingerprint did not use PostgreSQL')
        report['parity']=compare(baseline,observed)
        report['query_plans']=observed['query_plans']
        if report['parity']['differences']:raise ValueError('Logical fingerprint mismatch')
        api=work/'postgres_api.json'; extra=[] if args.sample_only else ['--all-db-hitters']
        code=run_module('tools.audit_phase8_local',[*extra,'--output',api],child)
        if api.exists():
            a=read_json(api);report['api']={k:a.get(k) for k in ('status','mode','database_dialect','profiles_checked','filter_cases','checks','failure_count','performance')}
        if code or report.get('api',{}).get('status')!='PHASE8_LOCAL_API_PASS' or report['api'].get('database_dialect')!='postgresql':raise RuntimeError('PostgreSQL API audit failed')
        if not args.sample_only and report['api'].get('profiles_checked')!=1335:raise ValueError('Full hitter coverage not established')
        report['status']='PHASE8_POSTGRES_SAMPLE_PASS' if args.sample_only else 'PHASE8_POSTGRES_REHEARSAL_PASS'
    except Exception as exc:
        report['error']=(str(exc).replace(password,'[redacted]'))[:1500]
    finally:
        if cid:
            try:
                docker('rm','-f','-v',cid); report['cleanup']=True
            except Exception as exc:
                report['cleanup_error']=str(exc).replace(password,'[redacted]');report['status']='PHASE8_POSTGRES_REHEARSAL_FAIL'
        args.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(report,indent=2))
    return int(report['status'] not in ('PHASE8_POSTGRES_REHEARSAL_PASS','PHASE8_POSTGRES_SAMPLE_PASS'))

if __name__=='__main__':raise SystemExit(main())
