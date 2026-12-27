"""Offline QQ regressions. Run with Python 3.11+ and -X utf8 from any directory."""
import argparse
from datetime import timedelta, timezone
import os
from pathlib import Path
import shutil
import subprocess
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
SERVICES = (DEPLOY/'qq-reminders', DEPLOY/'home-console', DEPLOY.parent/'gold-monitor',
            MAINTENANCE/'news', MAINTENANCE/'weather', MAINTENANCE/'images',
            MAINTENANCE/'standby', MAINTENANCE/'recovery')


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
    sys.path[:0] = [str(path) for path in (BRIDGE, DEPLOY/'owner-ops', MAINTENANCE/'usage',
                                          MEDIA, *SERVICES, MAINTENANCE)]
    if os.name == 'nt':
        # The fixtures use isolated temporary directories in one process.
        print('Windows test only: Linux flock is simulated.', flush=True)
        sys.modules['fcntl'] = SimpleNamespace(LOCK_EX=2, LOCK_NB=4, LOCK_UN=8, flock=lambda *_: None)
    try:
        zoneinfo.ZoneInfo('Asia/Shanghai')
    except ZoneInfoNotFoundError:
        print('No tzdata: using UTC+8 for contemporary Shanghai test dates.', flush=True)
        original = zoneinfo.ZoneInfo
        zoneinfo.ZoneInfo = lambda key: (timezone(timedelta(hours=8), key)
                                        if key == 'Asia/Shanghai' else original(key))


def integrated_sources(tmp):
    """Apply the deployed route adapters to disposable sources only."""
    from install_bridge_patch import patch_source
    from install_patch import patch_bridge
    from patch_voice_image import patch_smallc
    import patch_standby
    import patch_reconnect

    def assemble(path, *patches):
        source = path.read_text(encoding='utf-8')
        for patch in patches:
            source = patch(source)
        compile(source, path.name, 'exec')
        (tmp/path.name).write_text(source, encoding='utf-8')

    assemble(BRIDGE/'bridge.py', patch_bridge, patch_source, patch_smallc, patch_standby.smallc)
    assemble(BRIDGE/'group_chat.py', patch_standby.group)
    assemble(BRIDGE/'qq_maintenance.py', patch_standby.maintenance, patch_reconnect.health)
    assemble(MAINTENANCE/'smallc_login.py', patch_reconnect.login)
    assemble(MAINTENANCE/'weather/weather_morning.py', patch_reconnect.weather)
    assemble(MAINTENANCE/'news/news_watch.py', patch_reconnect.news)
    assemble(BRIDGE/'smallc_health_notice.py', patch_standby.notice)
    assemble(MAINTENANCE/'images/image_service.py', patch_standby.images)
    assemble(MAINTENANCE/'images/friend_chat.py', patch_standby.friends)


def run_all():
    # Separate interpreters keep bridge.py imports and test patches local to each suite.
    root = DEPLOY.parent
    failed = []
    for mode in ('', '--media', '--integrated', '--services'):
        print(f'\nPython {mode or "core"}', flush=True)
        cmd = [sys.executable, '-B', '-X', 'utf8', str(Path(__file__).resolve()), '--strict']
        if mode:
            cmd.append(mode)
        if subprocess.run(cmd, cwd=root).returncode:
            failed.append(mode or 'core')
    folders = (DEPLOY/'owner-ops', DEPLOY/'qq-dsh', BRIDGE, MAINTENANCE, *SERVICES)
    scripts = sorted(str(p.relative_to(root)) for folder in folders for p in folder.glob('test-*.mjs'))
    print(f'\nNode.js ({len(scripts)} files)', flush=True)
    node = shutil.which('node')
    if not node or not scripts:
        print('Node.js or test scripts missing', file=sys.stderr)
        failed.append('Node.js')
    elif subprocess.run([node, '--test', '--test-isolation=none', '--test-reporter=spec', *scripts],
                        cwd=root).returncode:
        failed.append('Node.js')
    if failed:
        print('Failed suites: ' + ', '.join(failed), file=sys.stderr)
    return int(bool(failed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--media', action='store_true', help='Test the media adapter in a temporary copy')
    modes.add_argument('--integrated', action='store_true', help='Assemble voice and standby routes in a temporary copy')
    modes.add_argument('--services', action='store_true', help='Run reminder, console, image, monitor and recovery tests')
    modes.add_argument('--all', action='store_true', help='Run all four Python suites and Node.js tests without skips')
    parser.add_argument('--strict', action='store_true', help='Reject skipped tests, including missing dependencies')
    args = parser.parse_args()
    if args.all:
        return run_all()
    configure()
    with tempfile.TemporaryDirectory() as tmp:
        if args.integrated:
            integrated_sources(Path(tmp))
            sys.path.insert(0, tmp)
            import standby
            standby.STATE = Path(tmp)/'standby.sqlite3'
            names = ['test_voice_pipeline', 'test_standby_routes']
        elif args.media:
            from install_bridge_patch import patch_source
            source = patch_source((BRIDGE/'bridge.py').read_text(encoding='utf-8'))
            (Path(tmp)/'bridge.py').write_text(source, encoding='utf-8')
            sys.path.insert(0, tmp)
            names = ['test_qq_media']
        elif args.services:
            names = [p.stem for folder in (*SERVICES, MAINTENANCE) for p in sorted(folder.glob('test_*.py'))
                     if p.stem not in ('test_voice_pipeline', 'test_standby_routes')]
        else:
            names = [p.stem for folder in (BRIDGE, DEPLOY/'owner-ops')
                     for p in sorted(folder.glob('test_*.py'))]
        suite = unittest.defaultTestLoader.loadTestsFromNames(names)
        result = unittest.TextTestRunner().run(suite)
        return int(not result.wasSuccessful() or bool((args.strict or args.integrated) and result.skipped))


if __name__ == '__main__':
    sys.exit(main())
