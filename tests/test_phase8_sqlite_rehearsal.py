import sqlite3
from contextlib import closing
import pytest
from tools.phase8_rehearse_sqlite import backup_sqlite, readonly


def test_backup_copies_wal_schema_and_rows(tmp_path):
    source = tmp_path / 'source with spaces.sqlite3'
    target = tmp_path / 'restored.sqlite3'
    with closing(sqlite3.connect(source)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('CREATE TABLE test (id INTEGER PRIMARY KEY, val TEXT); CREATE INDEX test_val ON test(val); INSERT INTO test VALUES (1, "a");')
        db.commit()
        result = backup_sqlite(source, target)
        assert result['schema_match'] and result['integrity_check'] == ['ok'] and result['foreign_key_violations'] == 0
        with closing(readonly(target)) as copy:
            assert copy.execute('SELECT * FROM test').fetchall() == [(1, 'a')]


def test_backup_refuses_existing_target(tmp_path):
    source = tmp_path / 'source.sqlite3'
    target = tmp_path / 'target.sqlite3'
    with closing(sqlite3.connect(source)) as db:
        db.execute('CREATE TABLE test (id INTEGER)')
    target.write_bytes(b'preserve me')
    with pytest.raises(FileExistsError):
        backup_sqlite(source, target)
    assert target.read_bytes() == b'preserve me'


def test_backup_refuses_same_file(tmp_path):
    source = tmp_path / 'source.sqlite3'
    with closing(sqlite3.connect(source)) as db:
        db.execute('CREATE TABLE test (id INTEGER)')
    with pytest.raises(ValueError):
        backup_sqlite(source, source)
