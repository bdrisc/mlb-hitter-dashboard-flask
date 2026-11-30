"""Install *frozen, version-pinned* original Batted-Ball Explorer as static assets.

Requires git, network access for first install. No Statcast DB changes. This
copies upstream index.html, assets/, data/ without editing their model code or
probability grids. The Flask wrapper adds player/year navigation separately.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
TARGET=ROOT/'app'/'contact_explorer'
REPO='https://github.com/bdrisc/batted-ball-explorer.git'
COMMIT='ca8fe27233e4de8ac86a3653cc69fe6cf528badc'
YEARS={2025:477,2026:488}

def validate(root:Path)->dict:
    files=['index.html','assets/explorer.js','assets/styles.css','data/grid.json',
           'data/players.json','data/summary.json']
    for f in files:
        if not (root/f).is_file():raise RuntimeError('Missing upstream explorer file: '+f)
    page=(root/'index.html').read_text(encoding='utf8')
    js=(root/'assets/explorer.js').read_text(encoding='utf8')
    for id in ('overlayYear','player','minSupport','space','slice','variant'):
        if f'id="{id}"' not in page:raise RuntimeError('Upstream UI contract changed: '+id)
    for path in ("'../data/grid.json'","'../data/players.json'","'../data/summary.json'"):
        if path not in js:raise RuntimeError('Upstream data loader contract changed: '+path)
    players=json.loads((root/'data/players.json').read_text(encoding='utf8'))
    if not isinstance(players,list):raise RuntimeError('Unexpected upstream player format')
    counts={year:sum(int(p.get('year',0))==year for p in players) for year in YEARS}
    if counts!=YEARS:raise RuntimeError(f'Upstream overlay cohort changed: {counts} != {YEARS}')
    keys={(p['year'],p['id']) for p in players}
    if len(keys)!=len(players):raise RuntimeError('Duplicate overlay identities')
    chunks={p.get('chunk') for p in players}
    for item in chunks:
        if not isinstance(item,str) or not item.startswith('contacts-') or not item.endswith('.json'):
            raise RuntimeError('Unexpected contact chunk reference '+str(item))
        if not (root/'data'/item).is_file():raise RuntimeError('Missing '+item)
    inventory={}
    for p in sorted(root.rglob('*')):
        if p.is_file() and (p.relative_to(root).parts[0] in ('data','assets') or p.name=='index.html'):
            relative=p.relative_to(root).as_posix()
            inventory[relative]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    return {'upstream_repo':REPO,'frozen_commit':COMMIT,'published_overlay_counts':counts,
            'overlay_contact_chunks':len(chunks),'files':inventory}

def install(source:Path):
    # Prepare and validate everything before touching a prior installation.
    manifest=validate(source)
    with tempfile.TemporaryDirectory(prefix='phase4_staging_',dir=str(TARGET.parent)) as folder:
        stage=Path(folder)/'contact_explorer'
        stage.mkdir()
        for part in ['index.html','assets','data']:
            src=source/part;dst=stage/part
            if src.is_dir():shutil.copytree(src,dst)
            else:shutil.copy2(src,dst)
        (stage/'PHASE4_FROZEN_SOURCE.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
        if TARGET.exists():shutil.rmtree(TARGET)
        shutil.move(str(stage),str(TARGET))
    return manifest

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--source',type=Path,help='Existing local checkout of batted-ball-explorer (offline alternative)')
    args=ap.parse_args()
    if args.source:
        source=args.source.resolve()
        if not source.is_dir():raise SystemExit('Local source checkout not found')
        # Offline inputs must carry original commit metadata when possible.
        if not (source/'.git').exists():
            raise SystemExit('Offline --source must be a git checkout with the frozen upstream commit')
        got=subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip()
        if got!=COMMIT:raise SystemExit(f'Wrong frozen upstream revision: {got} (expected {COMMIT})')
        manifest=install(source)
    else:
        if (TARGET/'PHASE4_FROZEN_SOURCE.json').exists():
            prior=json.loads((TARGET/'PHASE4_FROZEN_SOURCE.json').read_text(encoding='utf8'))
            if prior.get('frozen_commit')==COMMIT:
                manifest=validate(TARGET)
                if prior.get('files')==manifest['files']:
                    print(json.dumps({'status':'ALREADY_INSTALLED','files':len(manifest['files']),
                                      'overlays':manifest['published_overlay_counts'],'commit':COMMIT},indent=2))
                    return
                print('Saved Explorer asset checksum mismatch; refreshing the exact pinned upstream files.')
        with tempfile.TemporaryDirectory(prefix='frozen_bbe_') as folder:
            source=Path(folder)/'repo'
            subprocess.run(['git','clone','--depth','1',REPO,str(source)],check=True)
            got=subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip()
            if got!=COMMIT:
                # Always fetch the exact frozen revision; reject divergent repo state.
                subprocess.run(['git','fetch','--depth','1','origin',COMMIT],cwd=source,check=True)
                subprocess.run(['git','checkout','--detach',COMMIT],cwd=source,check=True)
                got=subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip()
            if got!=COMMIT:raise SystemExit('Frozen commit mismatch: '+got)
            manifest=install(source)
    print(json.dumps({'status':'INSTALLED_FROZEN_CONTACT_SPACE','files':len(manifest['files']),
                      'overlay_hitter_seasons':sum(manifest['published_overlay_counts'].values()),
                      'contact_chunks':manifest['overlay_contact_chunks'],'commit':COMMIT,
                      'destination':str(TARGET)},indent=2))

if __name__=='__main__':main()
