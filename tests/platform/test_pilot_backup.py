import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.pilot_backup import copy_database


class BackupTests(unittest.TestCase):
    def test_online_backup_restore_includes_committed_wal_and_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'source.db'
            backup = Path(directory) / 'backup.db'
            restored = Path(directory) / 'restored.db'
            with sqlite3.connect(source) as connection:
                connection.execute('PRAGMA journal_mode=WAL')
                connection.execute('CREATE TABLE pilot_users (id TEXT)')
                connection.execute('CREATE TABLE pilot_documents (content BLOB)')
                connection.execute('INSERT INTO pilot_users VALUES (?)', ('ficticio',))
                connection.execute('INSERT INTO pilot_documents VALUES (?)', (b'%PDF-ficticio',))
                connection.commit()
                copy_database(source, backup)
            copy_database(backup, restored)
            with sqlite3.connect(restored) as connection:
                self.assertEqual(connection.execute('SELECT content FROM pilot_documents').fetchone()[0], b'%PDF-ficticio')
                self.assertEqual(connection.execute('SELECT id FROM pilot_users').fetchone()[0], 'ficticio')
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                copy_database(source, backup)

    def test_invalid_source_leaves_no_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'invalid.db'
            destination = Path(directory) / 'backup.db'
            source.write_bytes(b'invalid database')
            with self.assertRaises(sqlite3.DatabaseError):
                copy_database(source, destination)
            self.assertFalse(destination.exists())
            with self.assertRaises(ValueError):
                copy_database(source, source)


if __name__ == '__main__':
    unittest.main()
