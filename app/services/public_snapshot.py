"""Explicit read-only portfolio snapshot; never silently use cohort league rates."""
from pathlib import Path
import hashlib
import json
import sqlite3


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def read_only_url(path):
    return 'sqlite:///' + Path(path).resolve(strict=True).as_uri() + '?mode=ro&immutable=1&uri=true'


def read_only_connection(path):
    return sqlite3.connect(Path(path).resolve(strict=True).as_uri() + '?mode=ro', uri=True)


def verified_manifest(directory):
    folder = Path(directory).resolve(strict=True)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    if manifest.get('status') != 'PUBLIC_HITTER_SNAPSHOT_PREPARED' or manifest.get('season') != 2026 or not manifest.get('exact_selected_row_parity'):
        raise ValueError('Not a prepared 2026 snapshot')
    ids = [p['mlbam_id'] for p in manifest['cohort']]
    size = len(ids)
    if size not in (50, 100) or len(set(ids)) != size or manifest['tables']['hitter_seasons'] != size:
        raise ValueError('Unexpected public cohort')
    for name in ('hitter_demo.sqlite3', 'league_zone_reference_2026.json'):
        file = folder / name
        meta = manifest['files'][name]
        if file.stat().st_size != meta['bytes'] or sha256(file) != meta['sha256']:
            raise ValueError('Snapshot hash mismatch: ' + name)
    return folder, manifest


def load_snapshot(directory):
    folder, manifest = verified_manifest(directory)
    path = folder / 'public_reference_support.json'
    envelope = json.loads(path.read_text(encoding='utf-8'))
    if envelope['schema_version'] != 1 or envelope['snapshot_manifest_sha256'] != sha256(folder / 'manifest.json'):
        raise ValueError('Public support file does not belong to this snapshot')
    reference = json.loads((folder / 'league_zone_reference_2026.json').read_text(encoding='utf-8'))
    ids = {p['mlbam_id'] for p in manifest['cohort']}
    cells = {(r['batter_side'], r['zone']): {k:r[k] for k in ('pitches','swings','whiffs')} for r in reference['cells']}
    if reference['season'] != 2026 or reference['source_pitch_rows'] != manifest['source_coverage']['2026']['pitch_rows'] or set(cells) != {(s,z) for s in ('L','R') for z in (*range(1,10),11,12,13,14)} or len(reference['cells']) != 26:
        raise ValueError('Invalid full-league zone reference')
    if any(not (0 <= c['whiffs'] <= c['swings'] <= c['pitches'] and c['pitches'] > 0) for c in cells.values()):
        raise ValueError('Invalid zone counts')
    decision = {}
    for pid, rows in envelope['decision_reference'].items():
        decision[int(pid)] = {(r[0],r[1],r[2]):(r[3],r[4]) for r in rows}
        if len(decision[int(pid)]) != len(rows) or any(not (0 <= r[4] <= r[3] and r[3] > 0) for r in rows):
            raise ValueError('Invalid decision reference')
    if set(decision) != ids:
        raise ValueError('Incomplete decision references')
    scoring = {tuple(row[k] for k in ('game_pk','at_bat_number','pitch_number','batter_id','pitcher_id')):row for row in envelope['scoring_rows']}
    if len(scoring) != len(envelope['scoring_rows']):
        raise ValueError('Duplicate scoring support row')
    return {'directory':folder, 'manifest':manifest, 'zone_reference':cells, 'decision_reference':decision, 'scoring_rows':scoring}


def require_parity_seal(folder):
    folder, manifest = verified_manifest(folder)
    size = len(manifest['cohort'])
    report = json.loads((folder / 'parity_report.json').read_text(encoding='utf-8'))
    if (report.get('status') != 'PUBLIC_HITTER_PARITY_PASS' or report.get('failures') or
            report.get('hitters') != size or report.get('requests_compared', 0) != size * 60 or
            report.get('snapshot_manifest_sha256') != sha256(folder / 'manifest.json') or
            report.get('support_sha256') != sha256(folder / 'public_reference_support.json')):
        raise ValueError('Public snapshot parity seal missing or mismatched')
