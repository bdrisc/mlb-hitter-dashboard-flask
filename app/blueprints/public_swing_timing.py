"""Read-only swing timing support for the explicitly sealed public cohort."""
from contextlib import closing
from pathlib import Path
import hashlib
import json
import sqlite3

from flask import Blueprint, current_app, jsonify, request

bp = Blueprint('public_swing_timing', __name__)
SCHEMA = 6
DB = 'swing_timing.sqlite3'
MANIFEST = 'swing_timing_manifest.json'
SEAL = 'swing_timing_parity.json'


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def connect(path):
    return sqlite3.connect(Path(path).resolve(strict=True).as_uri() + '?mode=ro&immutable=1', uri=True)


def load_support(snapshot, require_seal=False):
    folder = snapshot['directory']
    m = json.loads((folder / MANIFEST).read_text(encoding='utf-8'))
    cohort = {int(p['mlbam_id']): int(p['pitch_rows']) for p in snapshot['manifest']['cohort']}
    wanted = {str(k): v for k, v in cohort.items()}
    if len(cohort) != 100 or snapshot['manifest']['season'] != 2026:
        raise ValueError('Swing timing requires the verified 2026 top-100 snapshot')
    if (m.get('schema') != SCHEMA or m.get('season') != 2026 or m.get('status') != 'PUBLIC_TIMING_PREPARED'
            or m.get('snapshot_manifest_sha256') != sha(folder / 'manifest.json')
            or m.get('pitch_counts') != wanted or m.get('pitch_rows') != sum(cohort.values())
            or m.get('sidecar_sha256') != sha(folder / DB)):
        raise ValueError('Public swing timing support does not match the sealed snapshot')
    with closing(connect(folder / DB)) as c:
        inventory = dict(c.execute('SELECT mlbam_id,pitch_count FROM timing_profiles'))
        sides = json.loads(c.execute("SELECT value FROM timing_meta WHERE name='benchmarks'").fetchone()[0])
        if inventory != cohort or set(sides) != {'R','L','S'}:
            raise ValueError('Public timing cohort/benchmark mismatch')
    if require_seal:
        r = json.loads((folder / SEAL).read_text(encoding='utf-8'))
        if (r.get('status') != 'PUBLIC_TIMING_PARITY_PASS' or r.get('failures') != []
                or r.get('hitters') != 100 or r.get('baseline_pairs') != 600
                or r.get('full_season_profiles_matched') != 100
                or r.get('native_sample_checks',0) < 15 or r.get('out_of_scope_checks') != 'PASS'
                or r.get('timing_manifest_sha256') != sha(folder / MANIFEST)
                or r.get('snapshot_manifest_sha256') != m['snapshot_manifest_sha256']):
            raise ValueError('Public timing parity seal missing or mismatched')
    return {'path':folder / DB, 'ids':frozenset(cohort), 'benchmarks':sides}


@bp.get('/api/v1/hitters/<int:mlbam_id>/swing-timing')
def get_timing(mlbam_id):
    support = current_app.extensions.get('public_swing_timing')
    if not support or mlbam_id not in support['ids'] or request.args.get('season') != '2026':
        return jsonify(error='not_found'),404
    try:
        from app.services.phase3_analysis import validate_filters, _selected, bucket_key
        from app.services.private_timing_runtime.filtered import decode, filtered_profile
        names=('pitcher_hand','batter_side','count','count_group','zones','date_from','date_to','group_by','bucket','team','opponent','home_away')
        filters=validate_filters(season=2026, **{k:request.args[k] for k in names if k in request.args})
        with closing(connect(support['path'])) as c:
            blob, raw_benchmark, digest = c.execute('SELECT rows,benchmark,rows_sha256 FROM timing_profiles WHERE mlbam_id=?',(mlbam_id,)).fetchone()
        if hashlib.sha256(blob).hexdigest()!=digest:
            return jsonify(error='invalid_filter_rows_digest'),503
        result=filtered_profile(decode(blob),filters,_selected,bucket_key)
        benchmark=json.loads(raw_benchmark)
        side=filters['batter_side']
        if side and side!=benchmark['side']:
            benchmark=support['benchmarks'][side]
        result.update(schema=6,season=2026,mlbam_id=mlbam_id,benchmark=benchmark,benchmark_scope='full_season')
        return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)),400
    except (OSError,KeyError,TypeError,sqlite3.Error):
        return jsonify(error='invalid_filter_cache'),503
