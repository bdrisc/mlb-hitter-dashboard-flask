"""Regression checks for heterogeneous complete-cache and partial-backfill CSV headers."""
from __future__ import annotations

import gzip
import csv
import pytest

from tools.audit_phase4_visuals import source_checks


def _write(path, fieldnames, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, 'wt', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


REQUIRED = ['game_pk', 'at_bat_number', 'pitch_number', 'batter', 'game_type', 'description']
OPTIONAL = ['hc_x', 'hc_y', 'launch_speed', 'launch_angle', 'bb_type']


def test_mixed_full_and_partial_headers_do_not_fail_or_impute_tracking(tmp_path):
    root = tmp_path / 'cache'
    backfill = tmp_path / 'certification'
    for year in (2025, 2026):
        game = str(800000 + year)
        base = {'game_pk': game, 'at_bat_number': '1', 'batter': '777777', 'game_type': 'R'}
        _write(root / str(year) / 'period.csv.gz', REQUIRED + OPTIONAL, [
            {**base, 'pitch_number': '1', 'description': 'hit_into_play',
             'hc_x': '125', 'hc_y': '89', 'launch_speed': '102', 'launch_angle': '27', 'bb_type': 'fly_ball'},
            {**base, 'pitch_number': '2', 'description': 'swinging_strike',
             'hc_x': '', 'hc_y': '', 'launch_speed': '', 'launch_angle': '', 'bb_type': ''},
        ])
        # The reconciled recovery files deliberately omit ALL tracking columns.
        # Include a hypothetical in-play row to test absent columns on BBE too.
        _write(backfill / f'{year}_missing_pitch_events_partial.csv.gz', REQUIRED, [
            {**base, 'pitch_number': '3', 'description': 'automatic_ball'},
            {**base, 'pitch_number': '4', 'description': 'hit_into_play'},
        ])
    values = source_checks(root, backfill, {777777})
    for year in (2025, 2026):
        result = values[(year, 777777)]
        assert len(result['pitches']) == 4
        assert result['bbe'] == 2
        assert result['spray_valid'] == 1
        assert result['ev_la_valid'] == 1


def test_duplicate_keys_across_primary_and_recovery_still_rejected(tmp_path):
    root = tmp_path / 'cache'
    backfill = tmp_path / 'certification'
    for year in (2025, 2026):
        data = {'game_pk': str(900000 + year), 'at_bat_number': '1',
                'pitch_number': '1', 'batter': '777777',
                'game_type': 'R', 'description': 'automatic_ball'}
        _write(root / str(year) / 'period.csv.gz', REQUIRED, [data])
        _write(backfill / f'{year}_missing_pitch_events_partial.csv.gz', REQUIRED, [data])
    with pytest.raises(RuntimeError, match='Duplicate source pitch key'):
        source_checks(root, backfill, {777777})


def test_missing_required_key_gives_explicit_error(tmp_path):
    root = tmp_path / 'cache'
    backfill = tmp_path / 'certification'
    data = {'at_bat_number': '1', 'pitch_number': '1', 'batter': '777777',
            'game_type': 'R', 'description': 'automatic_ball'}
    _write(root / '2025' / 'period.csv.gz', REQUIRED[1:], [data])
    _write(backfill / '2025_missing_pitch_events_partial.csv.gz', REQUIRED, [])
    with pytest.raises(RuntimeError, match='missing required fields.*game_pk'):
        source_checks(root, backfill, {777777})
