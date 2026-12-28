"""Consistent SQLite snapshots and offline validation of a decrypted QQ backup."""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tarfile
import tempfile
import time


# Fixed filenames only. Never crawl a .private directory for configuration or credentials.
BUSINESS = {
    'reminders.sqlite3': 'qq-reminders/data/reminders.sqlite3',
    'news.sqlite3': 'server-maintenance/news/.private/news.sqlite3',
    'weather.sqlite3': 'server-maintenance/weather/.private/weather.sqlite3',
    'gold.sqlite3': 'gold-watch/.private/state.sqlite3',
    'group-control.sqlite3': 'qq-group/.private/control.sqlite3',
    'group.sqlite3': 'qq-group/records/archive.sqlite3',
}
REQUIRED = {'codex.sqlite3', 'harness.sqlite3'}
MANIFEST = 'backup-manifest.json'


def validate(db):
    if db.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
        raise ValueError('SQLite quick_check failed')
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
        raise ValueError('Empty database')


def _open_readonly(path, timeout):
    db = sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=timeout)
    try:
        # SQLite may defer opening the shared memory and WAL until the first read.
        db.execute('PRAGMA schema_version').fetchone()
        return db
    except BaseException:
        db.close()
        raise


def _idle_wal_stamp(path):
    stat = path.stat()
    for suffix in ('-wal', '-journal'):
        try:
            if path.with_name(path.name + suffix).stat().st_size:
                raise sqlite3.OperationalError('Cannot copy database with a pending journal')
        except FileNotFoundError:
            pass
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@contextmanager
def read_db(source, timeout=0.5):
    """Keep committed WAL rows visible even when the service has a read-only home."""
    path = source.resolve()
    try:
        db = _open_readonly(path, timeout)
    except sqlite3.OperationalError as exc:
        if (getattr(exc, 'sqlite_errorcode', 0) & 255 not in (sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY)
                or not path.is_file()):
            raise
        # An idle WAL database may need to create -shm and -wal on its next open.
        # Give SQLite a private copy only when the main file is stable and complete.
        with path.open('rb') as f:
            if f.read(20)[18:20] != b'\x02\x02':
                raise
        with tempfile.TemporaryDirectory(prefix='qq-read-') as temp:
            copy = Path(temp)/'snapshot.sqlite3'
            before = _idle_wal_stamp(path)
            shutil.copyfile(path, copy)
            if before != _idle_wal_stamp(path):
                raise sqlite3.OperationalError('Database changed during read-only copy') from exc
            with closing(_open_readonly(copy, timeout)) as db:
                yield db
    else:
        with closing(db):
            yield db


def snapshot(source, target):
    deadline = time.monotonic() + 45
    def check_deadline(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError('SQLite snapshot timeout')
    with read_db(source, timeout=5) as src, \
            closing(sqlite3.connect(target)) as dst:
        # Hold one read snapshot across all chunks. Reopening a read-only WAL
        # between steps can repeatedly reset a multi-page backup to page one.
        src.execute('BEGIN')
        try:
            src.execute('SELECT count(*) FROM sqlite_master').fetchone()
            src.backup(dst, pages=256, progress=check_deadline)
        finally:
            src.rollback()
        dst.execute('PRAGMA journal_mode=DELETE')
        validate(dst)


def describe(path):
    with path.open('rb') as data:
        return {'bytes': path.stat().st_size, 'sha256': hashlib.file_digest(data, 'sha256').hexdigest()}


def collect(temp, home, accounts):
    sources = {key: home/path for key, path in BUSINESS.items()}
    sources['group-USER_MEMORY.md'] = home/'qq-group/records/USER_MEMORY.md'
    for label, (_, directory, _) in accounts.items():
        sources[label+'.sqlite3'] = directory/'archive.sqlite3'
        for name in ('USER_MEMORY.md', 'persona.md', 'persona-approved.json', 'heart.sqlite3', 'qzone-likes.sqlite3'):
            sources[label+'-'+name] = directory/name
    report = {'version': 1, 'files': {}, 'absent': [], 'failed': {}}
    for name, source in sources.items():
        target = temp/name
        try:
            if source.is_symlink() or not source.resolve().is_relative_to(home.resolve()):
                raise ValueError('Unexpected backup source')
            if not source.exists() and name not in REQUIRED:
                report['absent'].append(name)
                continue
            if name.endswith('.sqlite3'):
                snapshot(source, target)
            else:
                shutil.copyfile(source, target)
            report['files'][name] = describe(target)
        except (sqlite3.Error, OSError, ValueError) as exc:
            if name in REQUIRED:
                raise
            report['failed'][name] = type(exc).__name__
    (temp/MANIFEST).write_text(json.dumps(report, sort_keys=True), encoding='utf-8')
    return report


def verify_archive(archive_path):
    """Read only an already decrypted archive. Never write to the live stores."""
    with tarfile.open(archive_path, 'r:gz') as archive, tempfile.TemporaryDirectory() as td:
        members = archive.getmembers()
        names = {m.name for m in members}
        if len(names) != len(members) or any(not m.isfile() for m in members):
            raise ValueError('Invalid archive entries')
        if MANIFEST not in names:
            raise ValueError('This archive has no verification manifest')
        with archive.extractfile(MANIFEST) as data:
            report = json.load(data)
        if (report['version'] != 1 or names != set(report['files']) | {MANIFEST}
                or not REQUIRED.issubset(names)):
            raise ValueError('Unexpected backup contents')
        # Use a fixed temporary filename, never a path supplied by the archive.
        for name, expected in report['files'].items():
            target = Path(td)/'check'
            with archive.extractfile(name) as source, target.open('wb') as output:
                shutil.copyfileobj(source, output)
            if describe(target) != expected:
                raise ValueError('Backup checksum mismatch')
            if name.endswith('.sqlite3'):
                with closing(sqlite3.connect(target.resolve().as_uri()+'?mode=ro', uri=True)) as db:
                    validate(db)
        return report


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    result = verify_archive(parser.parse_args().archive)
    print(json.dumps({'checked': len(result['files']), 'absent': result['absent'], 'failed': result['failed']}))
    raise SystemExit(1 if result['failed'] else 0)
