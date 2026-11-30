import pytest
from tools.phase8_rehearse_postgres import local_endpoint, parse_port, certified_source


def test_docker_endpoint_guard():
    assert local_endpoint('npipe:////./pipe/dockerDesktopLinuxEngine')
    assert local_endpoint('unix:///var/run/docker.sock')
    assert not local_endpoint('ssh://remote')
    assert not local_endpoint('tcp://192.168.1.10:2376')


def test_loopback_port_guard():
    assert parse_port('127.0.0.1:49211\n')==49211
    for value in ('0.0.0.0:49211','127.0.0.1:49211\n[::]:49211','127.0.0.1:0'):
        with pytest.raises(ValueError):parse_port(value)


def test_only_certified_restore(tmp_path):
    folder=tmp_path/'instance'/'phase8_rehearsal'/'restore-test'; folder.mkdir(parents=True)
    source=folder/'hitter_dashboard_restored.sqlite3';source.touch()
    report={'status':'PHASE8_SQLITE_REHEARSAL_PASS','parity':{'status':'PHASE8_FINGERPRINT_MATCH'},'restored_database':str(source.relative_to(tmp_path))}
    assert certified_source(report,tmp_path)==source
    other=tmp_path/'hitter_dashboard_restored.sqlite3';other.touch()
    with pytest.raises(ValueError):certified_source(dict(report,restored_database=str(other)),tmp_path)
    with pytest.raises(ValueError):certified_source(dict(report,status='FAIL'),tmp_path)
