"""Regression for contact audit accidentally loading the wrong snapshot."""
import hashlib
import json

import pytest

from app.services import savant_bat_tracking, contact_quality_reconciliation
from tools.audit_phase8_local import load_audit_references


def test_contact_reference_does_not_replace_bat_tracking(tmp_path, monkeypatch):
    report = tmp_path / 'contact_report.json'
    report.write_text(json.dumps({'seasons': {'2025': {'records': [
        {'id': 123, 'fresh': {'bbe': 5}}
    ]}}}), encoding='utf-8')
    bat = {'scope': 'regular_season_batter', 'seasons': {'2025': {'players': {'123': {'competitive_swings': 10}}}}}
    contact = {'report_sha256': hashlib.sha256(report.read_bytes()).hexdigest(),
               'seasons': {'2025': {'bunt_keys': [], 'sweet_keys': []}}}
    monkeypatch.setattr(savant_bat_tracking, 'load_snapshot', lambda: bat)
    monkeypatch.setattr(contact_quality_reconciliation, 'load_snapshot', lambda: contact)
    snapshot, refs = load_audit_references(report)
    assert snapshot is bat
    assert refs == {(2025, 123): {'bbe': 5}}
    assert load_audit_references() == (bat, None)
    report.write_text('{}', encoding='utf-8')
    with pytest.raises(ValueError, match='Contact report hash mismatch'):
        load_audit_references(report)
