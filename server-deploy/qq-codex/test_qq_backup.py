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
