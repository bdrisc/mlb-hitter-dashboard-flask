"""Regression: Windows global autocrlf must not mutate pinned upstream blobs."""
from __future__ import annotations
import os
import shutil
import subprocess
from pathlib import Path
import pytest
from tools import install_phase6_projection as installer


def _git(*args, cwd=None):
    return subprocess.run(['git', *map(str,args)], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout.strip()


@pytest.mark.skipif(not shutil.which('git'), reason='Git required for pinned source checkout')
def test_pinned_clone_preserves_upstream_lf_even_under_windows_global_autocrlf(tmp_path, monkeypatch):
    upstream=tmp_path / 'upstream'
    upstream.mkdir()
    _git('init','-q',upstream)
    _git('config','--local','user.email','integration-test@example.invalid',cwd=upstream)
    _git('config','--local','user.name','Integration Test',cwd=upstream)
    _git('config','--local','core.autocrlf','false',cwd=upstream)
    content=b'# Frozen model README\nOriginal line two\n'
    (upstream/'README.md').write_bytes(content)
    _git('add','README.md',cwd=upstream)
    _git('commit','-q','-m','create pinned test revision',cwd=upstream)
    commit=_git('rev-parse','HEAD',cwd=upstream)

    global_config=tmp_path/'gitconfig'
    global_config.write_text('[core]\n    autocrlf = true\n',encoding='utf-8')
    monkeypatch.setenv('GIT_CONFIG_GLOBAL',str(global_config))
    monkeypatch.setattr(installer,'REPO',str(upstream))
    monkeypatch.setattr(installer,'COMMIT',commit)

    clone=installer._download_repo(tmp_path/'checked_out')
    assert (clone/'README.md').read_bytes()==content
    assert _git('config','--local','--get','core.autocrlf',cwd=clone)=='false'
    assert _git('config','--local','--get','core.eol',cwd=clone)=='lf'
    assert installer.git_blob_id((clone/'README.md').read_bytes()) == _git('rev-parse','HEAD:README.md',cwd=clone)


def test_git_blob_verifier_still_rejects_modified_bytes(tmp_path,monkeypatch):
    content=b'first line\nsecond line\n'
    (tmp_path/'README.md').write_bytes(content)
    monkeypatch.setattr(installer,'UPSTREAM',{'README.md':(installer.git_blob_id(content),len(content))})
    assert installer.verify_upstream(tmp_path)
    (tmp_path/'README.md').write_bytes(content.replace(b'\n',b'\r\n'))
    with pytest.raises(ValueError,match='upstream file changed'):
        installer.verify_upstream(tmp_path)
