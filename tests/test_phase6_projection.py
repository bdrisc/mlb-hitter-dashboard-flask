"""Phase 6 frozen forecasting integration: no training, filtering or invented players."""
from __future__ import annotations
import json
import re
from pathlib import Path
import pytest
from app import create_app
from app.blueprints.main import PROJECTION_LAB_ASSETS, prepare_projection_lab_html
from tools.install_phase6_projection import git_blob_id, verify_upstream, create_cohort, TARGET, COMMIT


def test_phase6_html_additions_preserve_upstream_scenario_wiring():
    upstream = ('<html><head><script defer src="engine.js?v=3"></script>'
                '<script defer src="app.js"></script></head><body><main class="wrap">'
                '<header class="page-head"><h1>2027 wOBA Projection Model</h1></header>'
                '<p>Manual Linked</p></main></body></html>')
    output = prepare_projection_lab_html(upstream,bridge_url='/static/projection_lab_bridge.js',
                                         dashboard_url='/hitter-dashboard',skin_url='/static/projection_lab_shell.css')
    assert 'engine.js?v=3' in output and 'src="app.js"' in output
    assert '2027 wOBA Projection Model' in output and 'Manual Linked' in output
    assert 'href="/hitter-dashboard"' in output
    assert output.count('projection_lab_bridge.js') == 1
    assert output.count('projection_lab_shell.css') == 1
    assert 'iframe' not in output


def test_unsupported_upstream_markup_fails_closed():
    with pytest.raises(ValueError):
        prepare_projection_lab_html('<head></head><body></body>', bridge_url='/static/a',
                                    dashboard_url='/dashboard',skin_url='/static/b')


def test_git_object_integrity_and_cohort_are_strict(tmp_path,monkeypatch):
    from tools import install_phase6_projection as installer
    data=b'freeze me'
    (tmp_path/'engine.js').write_bytes(data)
    monkeypatch.setattr(installer,'UPSTREAM',{'engine.js':(git_blob_id(data),len(data))})
    assert len(verify_upstream(tmp_path)) == 1
    (tmp_path/'engine.js').write_bytes(b'changed!')
    with pytest.raises(ValueError,match='upstream file changed'):
        verify_upstream(tmp_path)
    synthetic={'metrics':[{'key':str(i)} for i in range(26)],
               'rows':[{'MLBAM_ID':100000+i,'Name':'Hitter '+str(i),'anchor':.3} for i in range(463)]}
    (tmp_path/'hitter_what_if_app_data.json').write_text(json.dumps(synthetic),encoding='utf-8')
    cohort=create_cohort(tmp_path)
    assert cohort['cohort_size']==463 and cohort['source_revision']==COMMIT
    synthetic['rows'][5]['MLBAM_ID']=synthetic['rows'][0]['MLBAM_ID']
    (tmp_path/'hitter_what_if_app_data.json').write_text(json.dumps(synthetic),encoding='utf-8')
    with pytest.raises(ValueError,match='Duplicate MLBAM'):
        create_cohort(tmp_path)


def test_projection_assets_allowlist_blocks_code_and_private_resources():
    assert 'hitter_what_if_app_data.json' in PROJECTION_LAB_ASSETS
    assert 'app.js' in PROJECTION_LAB_ASSETS and 'engine.js' in PROJECTION_LAB_ASSETS
    assert 'engine.py' not in PROJECTION_LAB_ASSETS
    assert 'integration_manifest.json' not in PROJECTION_LAB_ASSETS
    assert 'tests/test_python_engine.py' not in PROJECTION_LAB_ASSETS
    assert 'cohort.json' not in PROJECTION_LAB_ASSETS  # separate audited endpoint


def test_dashboard_and_standalone_routing():
    app=create_app({'TESTING':True,'SQLALCHEMY_DATABASE_URI':'sqlite:///:memory:',
                    'SQLALCHEMY_ENGINE_OPTIONS':{},'BEHIND_PROXY':False})
    with app.test_client() as client:
        html=client.get('/hitter-dashboard')
        assert html.status_code==200
        assert b'id="projection-lab-section"' in html.data
        assert b'id="projection-lab-link"' in html.data
        assert b'id="projection-lab-frame"' in html.data
        compact=client.get('/projection-lab/?compact=1&mlbam_id=592450')
        assert compact.status_code in (200,503)
        assert compact.headers['X-Frame-Options']=='SAMEORIGIN'
        assert compact.headers['Content-Security-Policy']=="frame-ancestors 'self'"
        if compact.status_code==200: assert b'projection-compact' in compact.data
        assert b'hitter_phase6.js' in html.data
        assert b'2027' in html.data
        assert html.headers['X-Frame-Options']=='DENY'
        assert client.get('/projection-lab/engine.py').status_code==404
        assert client.get('/projection-lab/tests/engine.test.cjs').status_code==404
        assert client.get('/projection-lab/integration_manifest.json').status_code==404
        if TARGET.is_dir() and (TARGET/'index.html').is_file():
            view=client.get('/projection-lab/?mlbam_id=592450')
            assert view.status_code==200
            assert b'2027 wOBA Projection Model' in view.data
            assert b'projection_lab_bridge.js' in view.data
            assert b'src="engine.js?v=3"' in view.data
            assert view.headers['X-Frame-Options']=='DENY'
            cohort=client.get('/projection-lab/cohort.json')
            assert cohort.status_code==200
            assert cohort.json['cohort_size']==463
            assert cohort.json['editable_fields']==26
        else:
            assert client.get('/projection-lab/').status_code==503
            assert client.get('/projection-lab/cohort.json').status_code==503


def test_browser_bridge_explicit_unsupported_cohort_and_2027_scope():
    js=(Path(__file__).resolve().parents[1] / 'app' / 'static' / 'projection_lab_bridge.js').read_text(encoding='utf-8')
    assert 'not among the 463 hitters' in js
    assert "search.dispatchEvent(new Event('input'" in js
    assert "select.dispatchEvent(new Event('change'" in js
    assert '2027 baseline and scenarios' in js
    dashboard=(Path(__file__).resolve().parents[1] / 'app' / 'static' / 'hitter_phase6.js').read_text(encoding='utf-8')
    assert 'hitter:profile-ready' in dashboard
    assert "{mlbam_id:id}" in dashboard
    assert '2027' in dashboard
    # Only the hitter identifier is passed to the independent 2027 projection.
    # Do not reject harmless documentation comments mentioning count filters.
    query_arguments = re.findall(r'new\s+URLSearchParams\(\s*(\{[^}]*\})\s*\)', dashboard)
    assert query_arguments == ['{mlbam_id:id}',"{compact:'1',mlbam_id:id}"]
    # Verify that runtime JS does not depend on pitch/count filters; comments
    # may describe the absence of such dependencies.
    executable_js = re.sub(r'/\*.*?\*/|^\s*//[^\n]*', '', dashboard,
                           flags=re.DOTALL | re.MULTILINE)
    assert not re.search(r'\b(?:count|pitcher_hand)\b', executable_js)
