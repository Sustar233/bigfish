import base64
from contextlib import closing
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sqlite3
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import qq_backup
import qq_maintenance as maintenance


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home/'qq-memory'
        self.root.mkdir()
        accounts = {}
        for name in ('codex', 'harness'):
            directory = self.home/name
            directory.mkdir()
            accounts[name] = (name, directory, None)
            with closing(sqlite3.connect(directory/'archive.sqlite3')) as db:
                db.execute('CREATE TABLE messages (id INTEGER)')
            (directory/'secret.json').write_text('NOT INCLUDED')
        self.enterContext(patch.multiple(maintenance, ROOT=self.root, ACCOUNTS=accounts))
        self.enterContext(patch('builtins.print'))

    def idle_wal(self):
        path = self.home/'idle.sqlite3'
        with closing(sqlite3.connect(path)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('CREATE TABLE events(id INTEGER); INSERT INTO events VALUES(42);')
        original = qq_backup._open_readonly
        def readonly_home(source, timeout):
            if source == path.resolve():
                error = sqlite3.OperationalError('cannot create shared memory')
                error.sqlite_errorcode = sqlite3.SQLITE_CANTOPEN
                raise error
            return original(source, timeout)
        self.enterContext(patch.object(qq_backup, '_open_readonly', side_effect=readonly_home))
        return path

    def test_idle_wal_in_read_only_home_uses_private_copy(self):
        path = self.idle_wal()
        original = path.read_bytes()
        with qq_backup.read_db(path) as db:
            self.assertEqual(db.execute('SELECT id FROM events').fetchone(), (42,))
            temp = Path(db.execute('PRAGMA database_list').fetchone()[2])
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('DELETE FROM events')
        self.assertFalse(temp.exists())
        self.assertEqual(path.read_bytes(), original)
        self.assertFalse(Path(str(path)+'-wal').exists())
        qq_backup.snapshot(path, self.home/'saved.sqlite3')
        with closing(sqlite3.connect(self.home/'saved.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT id FROM events').fetchone(), (42,))

    def test_unreadable_live_wal_never_falls_back_to_stale_database(self):
        path = self.idle_wal()
        with closing(sqlite3.connect(path)) as writer:
            writer.execute('INSERT INTO events VALUES(43)')
            writer.commit()
            with self.assertRaisesRegex(sqlite3.OperationalError, 'pending journal'):
                qq_backup.snapshot(path, self.home/'saved.sqlite3')
        self.assertFalse((self.home/'saved.sqlite3').exists())

    def test_read_only_copy_rejects_concurrent_checkpoint(self):
        path = self.idle_wal()
        copyfile = qq_backup.shutil.copyfile
        def change(source, target):
            copyfile(source, target)
            with closing(sqlite3.connect(source)) as db:
                db.execute('INSERT INTO events VALUES(43)')
                db.commit()
        with patch.object(qq_backup.shutil, 'copyfile', side_effect=change):
            with self.assertRaisesRegex(sqlite3.OperationalError, 'changed'):
                qq_backup.snapshot(path, self.home/'saved.sqlite3')

    def test_multi_chunk_backup_keeps_one_snapshot_during_wal_commit(self):
        path = self.home/'active.sqlite3'
        saved = self.home/'saved.sqlite3'
        writer = self.enterContext(closing(sqlite3.connect(path)))
        writer.executescript('''PRAGMA page_size=1024;
            PRAGMA journal_mode=WAL;
            CREATE TABLE events(id INTEGER, data BLOB);
            INSERT INTO events VALUES(1, zeroblob(400000));''')

        class Reader(sqlite3.Connection):
            def backup(self, target, *, pages, progress):
                def after_chunk(status, remaining, total):
                    if remaining and writer.total_changes == 1:
                        writer.execute('INSERT INTO events VALUES(2, NULL)')
                        writer.commit()
                    progress(status, remaining, total)
                super().backup(target, pages=pages, progress=after_chunk)

        with patch.object(qq_backup, '_open_readonly', return_value=sqlite3.connect(
                path.resolve().as_uri()+'?mode=ro', uri=True, factory=Reader)):
            qq_backup.snapshot(path, saved)
        self.assertEqual(writer.execute('SELECT count(*) FROM events').fetchone(), (2,))
        with closing(sqlite3.connect(saved)) as db:
            self.assertEqual(db.execute('SELECT id FROM events').fetchall(), [(1,)])

    def test_missing_required_archive_is_not_created_or_reported_as_success(self):
        path = self.home/'codex/archive.sqlite3'
        path.unlink()
        with patch.object(maintenance, 'collect_harness') as collect, patch('qq_notify.identities') as ids:
            with self.assertRaises(sqlite3.Error):
                maintenance.main(['--backup'])
            collect.assert_not_called()
            ids.assert_not_called()
        self.assertFalse(path.exists())
        self.assertEqual(list((self.root/'backups').iterdir()), [])

    def test_damaged_optional_source_keeps_previous_backups_and_reports_failure(self):
        bad = self.home/qq_backup.BUSINESS['weather.sqlite3']
        bad.parent.mkdir(parents=True)
        bad.write_bytes(b'broken sqlite database')
        (self.root/'backup-public.pem').write_bytes(b'dummy')
        old = self.root/'backups/previous.qqbak'
        old.parent.mkdir()
        old.write_bytes(b'original')
        os.utime(old, (0,0))
        with patch.object(maintenance, 'encrypt', return_value=b'fixture') as encrypt:
            with self.assertRaisesRegex(RuntimeError, 'Partial'):
                maintenance.backup()
        self.assertEqual(old.read_bytes(), b'original')
        saved = self.home/'test.tar.gz'
        saved.write_bytes(encrypt.call_args.args[0])
        report = qq_backup.verify_archive(saved)
        self.assertIn('weather.sqlite3', report['failed'])
        self.assertNotIn('weather.sqlite3', report['files'])

    @unittest.skipUnless(find_spec('cryptography'), 'requires the server cryptography library')
    def test_encrypted_roundtrip_recovers_committed_wal_and_delivery_receipt(self):
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        (self.root/'backup-public.pem').write_bytes(key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        path = self.home/qq_backup.BUSINESS['reminders.sqlite3']
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.executescript("""CREATE TABLE reminders(id TEXT,message TEXT);
                CREATE TABLE deliveries(reminder_id TEXT,message_id TEXT);
                INSERT INTO reminders VALUES('r','取快递');
                INSERT INTO deliveries VALUES('r','receipt');""")
            db.execute("INSERT INTO reminders VALUES('unfinished','not committed')")
            saved = maintenance.backup()
        packet = json.loads(saved.read_bytes())
        def decode(field):
            return base64.b64decode(packet[field], validate=True)
        aes_key = key.decrypt(decode('wrapped_key'), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                              algorithm=hashes.SHA256(), label=None))
        payload = AESGCM(aes_key).decrypt(decode('nonce'), decode('ciphertext'), b'QQ-PRIVATE-BACKUP-v1')
        archive = self.home/'decrypted.tar.gz'
        archive.write_bytes(payload)
        self.assertEqual(set(qq_backup.verify_archive(archive)['files']),
                         {'reminders.sqlite3', 'codex.sqlite3', 'harness.sqlite3'})
        restored = self.home/'restored.sqlite3'
        with tarfile.open(archive) as tar, tar.extractfile('reminders.sqlite3') as stream:
            restored.write_bytes(stream.read())
        with closing(sqlite3.connect(restored)) as db:
            self.assertEqual(db.execute('SELECT * FROM reminders').fetchall(), [('r','取快递')])
            self.assertEqual(db.execute('SELECT * FROM deliveries').fetchall(), [('r','receipt')])
