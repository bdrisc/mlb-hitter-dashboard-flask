"""Read-only full integration smoke tests; no data mutation or model refitting."""
from __future__ import annotations
import json
from flask import Flask
from app import create_app
from tools.install_phase6_projection import TARGET, verify_upstream, create_cohort, COMMIT


def run():
    hashes = verify_upstream(TARGET)
    cohort = create_cohort(TARGET)
    app = create_app({'TESTING': True})
    checks = {}
    with app.test_client() as c:
        dash = c.get('/hitter-dashboard')
        lab = c.get('/projection-lab/?mlbam_id=592450')
        cohort_route = c.get('/projection-lab/cohort.json')
        checks['dashboard_status']=dash.status_code==200
        checks['dashboard_player_link']=b'id="projection-lab-link"' in dash.data
        checks['dashboard_profile_hook']=b'hitter_phase6.js' in dash.data
        checks['navigation_link']=b'2027 Projection Lab' in dash.data
        checks['projection_route']=lab.status_code==200
        checks['original_title']=b'2027 wOBA Projection Model' in lab.data
        checks['original_engine_unchanged_refs']=b'engine.js?v=3' in lab.data and b'src="app.js"' in lab.data
        checks['mlbam_bridge']=b'projection_lab_bridge.js' in lab.data
        checks['back_to_dashboard']=b'Back to Hitter Dashboard' in lab.data
        checks['standalone_is_not_iframed']=b'<iframe' not in lab.data
        checks['dashboard_frame_denied']=dash.headers.get('X-Frame-Options')=='DENY'
        checks['projection_frame_denied']=lab.headers.get('X-Frame-Options')=='DENY'
        checks['cohort_api']=cohort_route.status_code==200 and cohort_route.json==cohort
        for p in ('app.js','engine.js','style.css','hitter_what_if_app_data.json','player-bios.json','plate.svg'):
            checks['asset_'+p] = c.head('/projection-lab/'+p).status_code==200
        checks['no_engine_py_exposure']=c.get('/projection-lab/engine.py').status_code==404
        checks['no_test_code_exposure']=c.get('/projection-lab/tests/engine.test.cjs').status_code==404
        checks['no_manifest_exposure']=c.get('/projection-lab/integration_manifest.json').status_code==404
        checks['no_unknown_data_exposure']=c.get('/projection-lab/does-not-exist').status_code==404
        checks['expected_cohort_size']=len(cohort['mlbam_ids'])==463
        checks['expected_metric_count']=cohort['editable_fields']==26
        checks['year_fixed_2027']=cohort['projection_year']==2027
        checks['source_commit_pinned']=cohort['source_revision']==COMMIT
    failed=[name for name,ok in checks.items() if not ok]
    if failed:raise RuntimeError('PHASE6_DASHBOARD_INTEGRATION_FAIL: '+', '.join(failed))
    return {'status':'PHASE6_DASHBOARD_INTEGRATION_PASS','route_and_contract_checks':len(checks),
            'failed':0,'source_revision':COMMIT,'upstream_files_verified':len(hashes),
            'frozen_hitter_count':463,'editable_metrics':26,'projection_year':2027,
            'filter_scope':'2027 frozen projection is independent of observed 2025/2026 filters'}


def main():
    print(json.dumps(run(),indent=2))


if __name__=='__main__':main()
