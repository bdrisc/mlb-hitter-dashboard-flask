"""Create a separate LOCAL repository candidate; never upload, initialize Git or deploy."""
from __future__ import annotations
import argparse, hashlib, json, shutil, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEALED = ('hitter_demo.sqlite3', 'manifest.json', 'league_zone_reference_2026.json',
          'public_reference_support.json', 'parity_report.json')
BASE = ('Dockerfile.public', 'Dockerfile.public.dockerignore', 'phase8_runtime_lock.txt', 'wsgi.py')
EXTRA = ('requirements.txt', 'requirements-dev.txt', 'requirements-data.txt', 'pyproject.toml', 'pytest.ini', 'alembic.ini')
CODE = {'.py','.html','.css','.js','.cjs','.mjs','.svg','.png','.jpg','.jpeg','.webp','.ico','.woff','.woff2','.ttf','.md','.txt','.ini','.mako','.toml'}
SKIP = {'__pycache__','.git','.pytest_cache','.venv','node_modules','instance','cache','raw','backups'}

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda:f.read(1<<20),b''):h.update(chunk)
    return h.hexdigest()

def read(p):return json.loads(p.read_text(encoding='utf-8'))

def stage(root, dest):
    root=root.resolve(strict=True);dest=dest.resolve()
    if dest.exists() or dest==root or root in dest.parents or dest in root.parents:
        raise ValueError('Use a NEW sibling directory outside the source project')
    baseline=read(root/'final_local_fingerprint.json'); assets=baseline['assets']
    if len(assets)!=51:raise ValueError('Expected exactly 51 certified assets')
    for rel,meta in assets.items():
        p=root/rel
        if not p.is_file() or digest(p)!=meta['sha256']:raise ValueError('Frozen asset mismatch: '+rel)
    verified=root/'public_release_verified'; parity=read(verified/'parity_report.json'); manifest=read(verified/'manifest.json')
    smoke=read(root/'public_hitter_image_smoke.json')
    if parity.get('status')!='PUBLIC_HITTER_PARITY_PASS' or parity.get('requests_compared')!=3000 or parity.get('failures') or parity.get('snapshot_manifest_sha256')!=digest(verified/'manifest.json') or parity.get('support_sha256')!=digest(verified/'public_reference_support.json'):
        raise ValueError('Public parity seal invalid')
    if len(manifest['cohort'])!=50 or manifest['season']!=2026:raise ValueError('Unexpected cohort')
    for name,meta in manifest['files'].items():
        if name not in SEALED or digest(verified/name)!=meta['sha256']:raise ValueError('Snapshot file mismatch: '+name)
    if smoke.get('status')!='PUBLIC_HITTER_IMAGE_PASS' or smoke.get('requests_compared')!=700 or not all(smoke['checks'].values()) or not smoke.get('cleanup'):
        raise ValueError('Successful production smoke report required')
    paths=set(BASE)|set(assets)|{'public_release_verified/'+p for p in SEALED}
    paths|={p for p in EXTRA if (root/p).is_file()}
    # Source and test/tool files only; certified data paths explicitly added above.
    for dirname in ('app','tests','tools','migrations'):
        for p in (root/dirname).rglob('*'):
            rel=p.relative_to(root);parts=rel.parts
            if not p.is_file() or any(x in SKIP or x.startswith('.') for x in parts) or p.suffix.lower() not in CODE:continue
            if dirname=='app' and len(parts)>1 and parts[1] in ('contact_explorer','projection_lab','research_data'):continue
            paths.add(rel.as_posix())
    for name in ('PHASE8_METRIC_METHODOLOGY.md','PUBLIC_SNAPSHOT_PARITY.md','PUBLIC_IMAGE_SMOKE.md'):
        if (root/'docs'/name).is_file():paths.add('docs/'+name)
    # Ensure no paths can escape the source, no symlinks/junctions, no giant GitHub blobs.
    inventory=[]
    for rel in sorted(paths):
        p=root/rel
        if not p.is_file() or p.resolve()!=p.absolute() or root not in p.resolve().parents:
            raise ValueError('Missing/redirected file: '+rel)
        if p.stat().st_size>=100*1024*1024:raise ValueError('GitHub-size file: '+rel)
        inventory.append({'path':rel,'bytes':p.stat().st_size,'sha256':digest(p)})
    dest.parent.mkdir(parents=True,exist_ok=True)
    temp=Path(tempfile.mkdtemp(prefix='.hitter-stage-',dir=dest.parent))
    try:
        for item in inventory:
            rel=item['path'];t=temp/rel;t.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(root/rel,t)
            if digest(t)!=item['sha256']:raise ValueError('Copy mismatch: '+rel)
        shutil.copyfile(root/'docs/PUBLIC_REPOSITORY_README.md',temp/'README.md')
        (temp/'.gitignore').write_text('__pycache__/\n*.py[cod]\n.venv/\n.env\n.env.*\ninstance/\n*.sqlite3-wal\n*.sqlite3-shm\n*.pem\n*.key\n.pytest_cache/\n',encoding='utf-8')
        report={'status':'PUBLIC_REPOSITORY_STAGED_LOCAL_ONLY','file_count':len(inventory)+2,'copied_bytes':sum(i['bytes'] for i in inventory),'largest_files':sorted(inventory,key=lambda x:-x['bytes'])[:10], 'asset_count':51,'snapshot_files':5,'hitters':50,'pitch_rows':manifest['tables']['pitches'],'previous_image_id':smoke['image_id'],'publication_clearance':'NOT_VERIFIED','scope':'Local review only; no Git operations, no upload, no secret-scan or independent staged-image test certification.'}
        # Inventory outside candidate; no local source paths in repo itself.
        if dest.exists():raise FileExistsError(dest)
        temp.rename(dest)
        report['destination']=str(dest)
        report['inventory']=str(dest.parent/(dest.name+'-inventory.json'))
        (dest.parent/(dest.name+'-inventory.json')).write_text(json.dumps(inventory,indent=2)+'\n',encoding='utf-8')
        return report
    finally:
        if temp.exists():shutil.rmtree(temp)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args()
    print(json.dumps(stage(ROOT,a.output_dir),indent=2))
if __name__=='__main__':main()
