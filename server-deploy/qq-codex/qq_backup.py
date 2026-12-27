"""Consistent SQLite snapshots and offline validation of a decrypted QQ backup."""
from contextlib import closing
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


def snapshot(source, target):
    # mode=ro keeps committed WAL entries visible without creating a missing database.
    deadline = time.monotonic() + 45
    def check_deadline(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError('SQLite snapshot timeout')
    with closing(sqlite3.connect(source.resolve().as_uri()+'?mode=ro', uri=True, timeout=5)) as src, \
            closing(sqlite3.connect(target)) as dst:
        src.backup(dst, pages=256, progress=check_deadline)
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
