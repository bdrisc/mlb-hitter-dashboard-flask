"""Prepare a new sealed timing-enabled snapshot after the base snapshot refresh.

Never modify the input snapshot, push to Git, or deploy. Reuse a fresh private
cache; only rebuild when its source fingerprint has changed. All data gates
must pass before the output directory becomes visible.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from tools.export_swing_timing import fresh, export, DB, MANIFEST, SEAL

ROOT=Path(__file__).resolve().parents[1]
BASE=('hitter_demo.sqlite3','manifest.json','league_zone_reference_2026.json',
      'public_reference_support.json','parity_report.json')

def run(script,*args):
    subprocess.run([sys.executable,str(script),*map(str,args)],check=True,cwd=ROOT)

def refresh(private,snapshot,output,builder):
    private=private.resolve(strict=True)
    snapshot=snapshot.resolve(strict=True)
    output=output.resolve()
    if output.exists() or output==snapshot or snapshot in output.parents or private in output.parents:
        raise ValueError('Choose a new output outside the input snapshot and private project')
    if private==ROOT or private in ROOT.parents or ROOT in private.parents:
        raise ValueError('Private installation and public repository must be separate')
    # The original base snapshot must be fully sealed; the timing export checks
    # its exact cohort, source values and all hashes. Do not mutate that input.
    if not all((snapshot/x).is_file() for x in BASE):
        raise ValueError('Prepare and validate the base public snapshot first')
    db=private/'instance/hitter_dashboard.sqlite3'
    if any(Path(str(db)+s).exists() for s in ('-wal','-journal')):
        raise ValueError('Close the private dashboard and all database writers')
    rebuilt=False
    try:
        fresh(private)
    except (ValueError,FileNotFoundError):
        if builder is None:
            raise ValueError('Private timing cache missing or stale; supply --builder-package (validated schema 6 package)')
        builder=builder.resolve(strict=True)
        if not all((builder/x).is_file() for x in ('build.py','verify_local.py','payload/filtered.py','payload/swing_timing_metrics.py')):
            raise ValueError('Invalid schema 6 builder package')
        for name in ('filtered.py','swing_timing_metrics.py'):
            if (builder/'payload'/name).read_bytes()!=(ROOT/'app/services/private_timing_runtime'/name).read_bytes():
                raise ValueError('Builder runtime differs from public runtime: '+name)
        run(builder/'build.py','--root',private)
        run(builder/'verify_local.py','--root',private)
        fresh(private)
        rebuilt=True
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='timing-refresh-',dir=output.parent) as temp:
        stage=Path(temp)/'snapshot'
        stage.mkdir()
        for name in BASE:shutil.copyfile(snapshot/name,stage/name)
        # No previously exported timing sidecar or seal is copied.
        export(private,stage)
        # Evidence must be outside both application roots; keep hashes temporary.
        with tempfile.TemporaryDirectory(prefix='timing-expected-') as evidence_dir:
            evidence=Path(evidence_dir)/'expected.json'
            verify=ROOT/'tools/verify_public_swing_timing.py'
            run(verify,'--mode','private','--root',private,'--snapshot',stage,'--evidence',evidence)
            run(verify,'--mode','public','--root',ROOT,'--snapshot',stage,'--evidence',evidence)
        report=json.loads((stage/SEAL).read_text(encoding='utf-8'))
        if report.get('status')!='PUBLIC_TIMING_PARITY_PASS' or report.get('failures'):
            raise ValueError('Timing parity gate failed')
        if output.exists():raise FileExistsError(output)
        stage.rename(output)
    result={'status':'PASS_TIMING_REFRESH_STAGED','output':str(output),
            'private_cache_rebuilt':rebuilt,'requests_compared':report['requests_compared'],
            'hitters':report['hitters'],'production_writes':0}
    print(json.dumps(result,indent=2),flush=True)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('private-root','snapshot','output'):
        p.add_argument('--'+name,type=Path,required=True)
    p.add_argument('--builder-package',type=Path)
    a=p.parse_args()
    refresh(a.private_root,a.snapshot,a.output,a.builder_package)

if __name__=='__main__':main()
