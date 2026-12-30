import sqlite3
import pytest
from fastapi.testclient import TestClient
from src.platform.app import create_app
from scripts.pilot_backup import copy_database


def test_backup_restore_without_overwriting(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet
    monkeypatch.setenv("PLATFORM_MFA_KEY", Fernet.generate_key().decode())
    source, backup, restored = [tmp_path / n for n in ('source.db', 'backup.db', 'restored.db')]
    with TestClient(create_app('sqlite:///' + str(source))):
        pass
    with sqlite3.connect(source) as db:
        db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, label TEXT)')
        db.execute("INSERT INTO events VALUES (1, 'piloto')")
    copy_database(source, backup)
    with sqlite3.connect(source) as db:
        db.execute('DELETE FROM events')
    with pytest.raises(FileExistsError):
        copy_database(source, backup)
    copy_database(backup, restored)
    with sqlite3.connect(restored) as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert db.execute('SELECT * FROM events').fetchall() == [(1, 'piloto')]

