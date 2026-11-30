"""Frozen upstream asset-manifest contract checks (fixture, no network)."""
import json
import pytest
from tools.install_phase4_explorer import validate,COMMIT


def example(tmp_path):
    (tmp_path/'assets').mkdir();(tmp_path/'data').mkdir()
    (tmp_path/'index.html').write_text('<body>'+''.join(f'<div id="{id}"></div>' for id in
        ('overlayYear','player','minSupport','space','slice','variant'))+'</body>',encoding='utf8')
    (tmp_path/'assets'/'explorer.js').write_text(
        "readJSON('../data/grid.json');readJSON('../data/players.json');readJSON('../data/summary.json')",encoding='utf8')
    (tmp_path/'assets'/'styles.css').write_text('body{}',encoding='utf8')
    (tmp_path/'data'/'grid.json').write_text('"frozen"',encoding='utf8')
    (tmp_path/'data'/'summary.json').write_text('{}',encoding='utf8')
    rows=[]
    for year,count in ((2025,477),(2026,488)):
        for ix in range(count):rows.append({'id':500000+ix,'year':year,'chunk':f'contacts-{year}-0.json'})
        (tmp_path/'data'/f'contacts-{year}-0.json').write_text('{}',encoding='utf8')
    (tmp_path/'data'/'players.json').write_text(json.dumps(rows),encoding='utf8')
    return rows


def test_frozen_assets_require_complete_cohort(tmp_path):
    example(tmp_path)
    manifest=validate(tmp_path)
    assert manifest['frozen_commit']==COMMIT
    assert manifest['published_overlay_counts']=={2025:477,2026:488}
    assert manifest['overlay_contact_chunks']==2
    (tmp_path/'data'/'contacts-2026-0.json').unlink()
    with pytest.raises(RuntimeError,match='Missing'):
        validate(tmp_path)


def test_frozen_duplicate_overlay_id_rejected(tmp_path):
    rows=example(tmp_path)
    rows[-1]['id']=rows[-2]['id']
    (tmp_path/'data'/'players.json').write_text(json.dumps(rows),encoding='utf8')
    with pytest.raises(RuntimeError,match='Duplicate'):
        validate(tmp_path)
