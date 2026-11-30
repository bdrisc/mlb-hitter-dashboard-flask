import pytest
from pathlib import Path
from tools.phase8_fingerprint import compare_prior,validate_runtime_assets,REQUIRED_RUNTIME_ASSETS,REFERENCE_FILES

def example():
    return {'schema_version':1,'tables':{'pitches':{'rows':1,'sha256':'abc'}},'assets':{p:{'sha256':'test'} for p in REQUIRED_RUNTIME_ASSETS}}

def test_missing_runtime_asset_fails_closed():
    a=example()['assets'];a.pop(REFERENCE_FILES[0]);
    with pytest.raises(ValueError):validate_runtime_assets(a)

def test_prior_comparison():
    a=example();b=example();a['assets'].pop(REFERENCE_FILES[0]);assert compare_prior(a,b)['status']=='FINAL_PRIOR_FINGERPRINT_PASS'
    b['tables']['pitches']['sha256']='changed';assert compare_prior(a,b)['differences']==['tables/pitches']
    b=example();b['assets'][REFERENCE_FILES[1]]['sha256']='changed';assert compare_prior(a,b)['status']=='FINAL_PRIOR_FINGERPRINT_FAIL'

def test_container_reference_allowlist():
    root=Path(__file__).resolve().parents[1];ignore=(root/'.dockerignore').read_text();docker=(root/'Dockerfile').read_text()
    assert all('!'+p in ignore.splitlines() for p in REFERENCE_FILES)
    assert 'COPY --chown=app:app data/reference/ ./data/reference/' in docker
