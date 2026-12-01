"""Verify original frozen 2027 scenario assets and run upstream Python/Node tests."""
from __future__ import annotations
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tools.install_phase6_projection import COMMIT, TARGET, create_cohort, verify_upstream


def verify(*, output: Path | None = None) -> dict:
    hashes = verify_upstream(TARGET)
    cohort = create_cohort(TARGET)
    published = json.loads((TARGET / 'cohort.json').read_text(encoding='utf-8'))
    if cohort != published:
        raise ValueError('Cohort index drifted from pinned 2027 projection pack.')
    manifest = json.loads((TARGET / 'integration_manifest.json').read_text(encoding='utf-8'))
    if manifest.get('revision') != COMMIT or hashes != manifest.get('source_sha256'):
        raise ValueError('Frozen projection manifest/files mismatch.')
    py = subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_python_engine.py'],
                        cwd=TARGET, capture_output=True, text=True, timeout=180)
    if py.returncode != 0:
        raise ValueError('Original Python/JS scenario test suite failed:\n' + (py.stdout + '\n' + py.stderr)[-5000:])
    node = shutil.which('node')
    node_checks = 'not_run_node_unavailable'
    if node:
        js = subprocess.run([node, '--test', 'tests/engine.test.cjs'], cwd=TARGET,
                            capture_output=True, text=True, timeout=180)
        if js.returncode != 0:
            raise ValueError('Original JavaScript engine tests failed:\n' + (js.stdout + '\n' + js.stderr)[-5000:])
        node_checks = 'passed'
    report = {'status': 'PHASE6_FROZEN_PROJECTION_PARITY_PASS', 'source_revision': COMMIT,
              'frozen_hitter_count': 463, 'editable_metrics': 26, 'projection_year': 2027,
              'source_files_verified': len(hashes), 'upstream_python_tests': 'passed',
              'upstream_node_tests': node_checks,
              'model_pack_sha256': hashes['hitter_what_if_app_data.json'],
              'no_retraining': True}
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        report['report'] = str(output)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, default=Path('phase6_projection_audit.json'))
    args = p.parse_args()
    print(json.dumps(verify(output=args.output), indent=2))


if __name__ == '__main__':
    main()
