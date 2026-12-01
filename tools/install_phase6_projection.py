"""Install the unchanged, pinned Challenger F 2027 forecast and response engine.

The 6.4-MB frozen export is downloaded from the original repository on the
USER'S computer, not regenerated here. No model fitting or baseline rewriting.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = 'https://github.com/bdrisc/mlb-woba-projection.git'
COMMIT = 'a28f34c3bb318cbba7743cb6de0cf6ac9ef47c2d'
# Git blob hashes are content-addressed, so even a non-git --source directory
# can be independently verified against the exact pinned upstream bytes.
UPSTREAM = {
    'README.md': ('520ed3aa634814c5af4ab5a43abcb7f3cec1447b', 4507),
    'app.js': ('ab158ca73d7355c3252d75d9d5d41a6279f3113b', 10574),
    'engine.js': ('c5c99f1b63023dbb8ad8bbbddeaf38af6bf66004', 11242),
    'engine.py': ('4a947b21cf6417d2a062629c12168474a277e7bc', 16475),
    'hitter_what_if_app_data.json': ('e790df2598e24054529252420ee20c2551b1b93f', 6681919),
    'index.html': ('7c21e8d9e245621110510c73ea592c1a0b62972b', 3457),
    'plate.svg': ('291db2a276dbe85e9c2659a7aa4c7a60cf0f84cf', 198),
    'player-bios.json': ('35d90056e3dcfda6f880208771222b81bef8ad5d', 127368),
    'style.css': ('f0ad3781e8aac17dcd12c38a5bb4df202aa0ecf3', 6173),
    'tests/engine.test.cjs': ('e3f4de9f9782d4cfada723db25cf19f003f70e4f', 4272),
    'tests/test_python_engine.py': ('caa85215d9269d85b4b966cae3beeac5dc294dac', 4932),
    'frozen_F_2027.csv': ('1ff9cdfff2bedd1fbfbecaebf21222588f1beafd', 125662),
    'frozen_manifest.json': ('7cb97934dd106b25c56222e683ac05aa09b8da6e', 922),
}
ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'app' / 'projection_lab'


def git_blob_id(contents: bytes) -> str:
    return hashlib.sha1(b'blob ' + str(len(contents)).encode('ascii') + b'\0' + contents).hexdigest()


def verify_upstream(source: Path) -> dict:
    """Fail closed if any byte differs from pinned GitHub upstream commit."""
    hashes = {}
    for filename, (expected_blob, expected_size) in UPSTREAM.items():
        file = source / filename
        if not file.is_file():
            raise ValueError(f'2027 projection upstream file missing: {filename}')
        raw = file.read_bytes()
        if len(raw) != expected_size or git_blob_id(raw) != expected_blob:
            raise ValueError(f'2027 projection upstream file changed: {filename}. Refusing an unreviewed model version.')
        hashes[filename] = hashlib.sha256(raw).hexdigest()
    return hashes


def create_cohort(source: Path) -> dict:
    raw = json.loads((source / 'hitter_what_if_app_data.json').read_text(encoding='utf-8'))
    rows, metrics = raw.get('rows'), raw.get('metrics')
    if not isinstance(rows, list) or not isinstance(metrics, list) or len(rows) != 463 or len(metrics) != 26:
        raise ValueError('Frozen model cohort/26-input contract changed.')
    ids = []
    for record in rows:
        value = record.get('MLBAM_ID')
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError('Invalid MLBAM ID in 2027 projection model.')
        if not isinstance(record.get('Name'), str) or not isinstance(record.get('anchor'), (int, float)):
            raise ValueError('Incomplete frozen 2027 baseline in projection model.')
        ids.append(value)
    if len(set(ids)) != 463:
        raise ValueError('Duplicate MLBAM IDs in frozen projection cohort.')
    return {'schema': 1, 'projection_year': 2027, 'cohort_size': 463,
            'editable_fields': 26, 'source_revision': COMMIT, 'mlbam_ids': sorted(ids)}


def _download_repo(folder: Path) -> Path:
    if not shutil.which('git'):
        raise RuntimeError('Git is not installed. Download the pinned repository ZIP and pass its extracted folder with --source.')
    subprocess.run(['git', 'clone', '--quiet', '--no-checkout', REPO, str(folder)],
                   check=True, timeout=180)
    # Windows Git frequently inherits core.autocrlf=true from global settings.
    # That rewrites the pinned LF text blobs as CRLF in the *working tree*,
    # causing byte-for-byte Git blob verification to fail (often README.md).
    # Set repository-local checkout behavior BEFORE the very first checkout;
    # do not relax the upstream SHA/size checks or modify the frozen pack.
    subprocess.run(['git', '-C', str(folder), 'config', '--local', 'core.autocrlf', 'false'],
                   check=True, timeout=30)
    subprocess.run(['git', '-C', str(folder), 'config', '--local', 'core.eol', 'lf'],
                   check=True, timeout=30)
    # Always fetch AND check out the pinned commit, not whatever is latest on main.
    subprocess.run(['git', '-C', str(folder), 'fetch', '--quiet', 'origin', COMMIT],
                   check=True, timeout=180)
    subprocess.run(['git', '-C', str(folder), 'checkout', '--quiet', '--detach', COMMIT],
                   check=True, timeout=90)
    result = subprocess.run(['git', '-C', str(folder), 'rev-parse', 'HEAD'],
                            capture_output=True, text=True, check=True)
    if result.stdout.strip() != COMMIT:
        raise ValueError('Source checkout did not match pinned 2027 engine revision.')
    return folder


def install(source: Path | None = None, *, replace: bool = False) -> dict:
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    if TARGET.exists() and not replace:
        hashes = verify_upstream(TARGET)
        cohort = create_cohort(TARGET)
        index = TARGET / 'cohort.json'
        if not index.is_file() or json.loads(index.read_text(encoding='utf-8')) != cohort:
            raise ValueError('Existing projection installation has an invalid cohort index. Run --replace to repair.')
        return {'status': 'PHASE6_PINNED_PROJECTION_ALREADY_INSTALLED', 'hitter_count': 463,
                'editable_fields': 26, 'revision': COMMIT, 'files_verified': len(hashes)}

    with tempfile.TemporaryDirectory(prefix='phase6-source-') as tmp:
        origin = Path(source).expanduser().resolve() if source else _download_repo(Path(tmp) / 'upstream')
        hashes = verify_upstream(origin)
        cohort = create_cohort(origin)
        staging = TARGET.parent / ('.projection_lab_staging')
        if staging.exists():
            raise ValueError('A previous staging directory exists; inspect it before attempting another install.')
        try:
            staging.mkdir()
            for relative in UPSTREAM:
                dst = staging / relative
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(origin / relative, dst)
            (staging / 'cohort.json').write_text(json.dumps(cohort, indent=2) + '\n', encoding='utf-8')
            manifest = {'source_repo': REPO, 'revision': COMMIT, 'format': 'unchanged frozen upstream',
                        'model_training': 'not performed', 'source_sha256': hashes}
            (staging / 'integration_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
            # Validate copied bytes, not merely source directory.
            verify_upstream(staging)
            if TARGET.exists():
                backup = TARGET.parent / '.projection_lab_previous'
                if backup.exists():
                    raise ValueError('Previous installation backup already exists; inspect it first.')
                TARGET.rename(backup)
                try:
                    staging.rename(TARGET)
                except Exception:
                    backup.rename(TARGET)
                    raise
                shutil.rmtree(backup)
            else:
                staging.rename(TARGET)
        finally:
            if staging.exists():
                shutil.rmtree(staging)
    return {'status': 'PHASE6_PINNED_PROJECTION_INSTALLED', 'hitter_count': 463,
            'editable_fields': 26, 'revision': COMMIT, 'files_verified': len(hashes),
            'model_files_unmodified': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, help='Previously downloaded original repo folder (optional).')
    parser.add_argument('--replace', action='store_true', help='Replace an existing installation after hash checks.')
    args = parser.parse_args()
    print(json.dumps(install(args.source, replace=args.replace), indent=2))


if __name__ == '__main__':
    main()
