"""Offline QQ regressions. Run with Python 3.11+ and -X utf8 from any directory."""
import argparse
from datetime import timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from zoneinfo import ZoneInfoNotFoundError
import zoneinfo


DEPLOY = Path(__file__).resolve().parent
BRIDGE = DEPLOY / 'qq-codex'
MAINTENANCE = DEPLOY.parent / 'server-maintenance'
MEDIA = DEPLOY.parent / 'server-media'


def guard(event, args):
    if event in ('subprocess.Popen', 'os.system'):
        raise AssertionError('Real subprocesses are disabled in QQ tests')
    if event == 'socket.connect':
        address = args[1]
        if not isinstance(address, tuple) or address[0] != '127.0.0.1':
            raise AssertionError('Only loopback HTTP is permitted in QQ tests')


def configure():
    os.environ['USAGE_METER_DISABLED'] = '1'
    sys.addaudithook(guard)
    sys.path[:0] = [str(path) for path in (BRIDGE, DEPLOY/'owner-ops', MAINTENANCE/'news',
                                          MAINTENANCE/'usage', MEDIA)]
    if os.name == 'nt':
        # The fixtures use isolated temporary directories in one process.
        print('Windows test only: Linux flock is simulated.', flush=True)
        sys.modules['fcntl'] = SimpleNamespace(LOCK_EX=1, flock=lambda *_: None)
    try:
        zoneinfo.ZoneInfo('Asia/Shanghai')
    except ZoneInfoNotFoundError:
        print('No tzdata: using UTC+8 for contemporary Shanghai test dates.', flush=True)
        original = zoneinfo.ZoneInfo
        zoneinfo.ZoneInfo = lambda key: (timezone(timedelta(hours=8), key)
                                        if key == 'Asia/Shanghai' else original(key))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--media', action='store_true', help='Test the media adapter in a temporary copy')
    args = parser.parse_args()
    configure()
    with tempfile.TemporaryDirectory() as tmp:
        if args.media:
            from install_bridge_patch import patch_source
            source = patch_source((BRIDGE/'bridge.py').read_text(encoding='utf-8'))
            (Path(tmp)/'bridge.py').write_text(source, encoding='utf-8')
            sys.path.insert(0, tmp)
            names = ['test_qq_media']
        else:
            names = [p.stem for folder in (BRIDGE, DEPLOY/'owner-ops')
                     for p in sorted(folder.glob('test_*.py'))]
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        result = unittest.TextTestRunner().run(suite)
        return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
