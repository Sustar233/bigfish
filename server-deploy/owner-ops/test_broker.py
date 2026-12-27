"""Offline broker tests. No command, model, or QQ request may run."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import broker
import client


class BrokerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.tasks = root / 'tasks'
        self.tasks.mkdir()
        self.pool = Mock()
        self.enterContext(patch.multiple(broker, ROOT=root, POOL=self.pool, RUNNING={}, OWNER='1000000001'))
        self.spawn = self.enterContext(patch.object(broker.subprocess, 'Popen'))
        self.stop = self.enterContext(patch.object(broker, 'stop'))
        self.origin = 'smallc-private-' + broker.OWNER
        self.request = dict(action='run', provider='codex', task='检查目录', mode='read_only',
                            request_key='msg1', channel='private', owner=broker.OWNER, origin=self.origin)

    def dispatch(self, **changes):
        return broker.dispatch({**self.request, **changes})

    def execute(self):
        self.pool.submit.call_args.args[0](*self.pool.submit.call_args.args[1:])

    def test_invalid_permissions_never_start_a_task(self):
        for changes in ({'owner':'0'}, {'channel':'group'}, {'origin': self.origin+'0'},
                        {'mode':'readOnly'}, {'mode':None}, {'provider':'harness','mode':'read_only'}):
            with self.assertRaises((PermissionError, ValueError)):
                self.dispatch(**changes)
        self.pool.submit.assert_not_called()

    def test_one_reservation_and_one_result_per_request(self):
        with ThreadPoolExecutor(max_workers=8) as senders:
            jobs = list(senders.map(lambda _: self.dispatch(), range(24)))
        self.assertEqual(len({j['id'] for j in jobs}), 1)
        self.pool.submit.assert_called_once()
        with self.assertRaises(RuntimeError):
            self.dispatch(request_key='other')
        with self.assertRaises(ValueError):
            self.dispatch(task='换个任务')
        with self.assertRaises(ValueError):
            self.dispatch(mode='workspace_write')
        with self.assertRaises(PermissionError):
            self.dispatch(origin='onebot-private-'+broker.OWNER, action='cancel', task_id=jobs[0]['id'])
        self.assertNotIn('检查目录', next(self.tasks.glob('*.json')).read_text('utf-8'))

    def test_old_index_after_restart_is_not_reexecuted(self):
        job = self.dispatch()
        for path in self.tasks.glob('*.request'):
            path.unlink()
        key = hashlib.sha256((self.origin+'codexmsg1').encode()).hexdigest()
        (self.tasks/(key+'.request')).write_text(job['id'])
        job.pop('fingerprint', None)
        broker.save(job)
        broker.RUNNING.clear()
        self.assertEqual(self.dispatch()['status'], 'interrupted')
        self.pool.submit.assert_called_once()

    def test_failed_registration_frees_slot_for_retry(self):
        with patch.object(broker, 'save', side_effect=OSError('disk')):
            with self.assertRaises(OSError):
                self.dispatch()
        self.assertFalse(broker.RUNNING)
        self.pool.submit.side_effect = RuntimeError('scheduler')
        with self.assertRaises(RuntimeError):
            self.dispatch()
        self.assertFalse(broker.RUNNING)
        self.pool.submit.side_effect = None
        self.assertEqual(self.dispatch()['status'], 'running')
        self.assertEqual(self.pool.submit.call_count, 2)

    def test_cancel_before_worker_starts(self):
        job = self.dispatch()
        self.dispatch(action='cancel', task_id=job['id'])
        self.execute()
        self.spawn.assert_not_called()
        self.assertEqual(self.dispatch()['status'], 'cancelled')
        self.assertFalse(broker.RUNNING)

    def test_completed_tasks_return_only_final_output_once(self):
        for provider in ('codex', 'harness'):
            request = dict(provider=provider, mode='workspace_write', request_key=provider)
            job = self.dispatch(**request)
            if provider == 'codex':
                (self.tasks/(job['id']+'.reply')).write_text('已完成检查', encoding='utf-8')
            process = self.spawn.return_value
            process.returncode = 0
            process.communicate.return_value = ('private trace' if provider == 'codex' else '已完成检查', '')
            self.execute()
            result = self.dispatch(**request)
            self.assertEqual((result['id'],result['status'],result['result']), (job['id'],'returned','已完成检查'))
        self.assertEqual(self.pool.submit.call_count, 2)

    def test_index_write_failure_never_starts_a_worker(self):
        original = broker.write_atomic
        def fail_index(path, text):
            if path.suffix == '.request':
                raise OSError('index unavailable')
            original(path, text)
        with patch.object(broker,'write_atomic',side_effect=fail_index):
            with self.assertRaises(OSError):
                self.dispatch()
        self.pool.submit.assert_not_called()
        self.assertFalse(broker.RUNNING)
        self.assertEqual(list(self.tasks.iterdir()), [])
        self.assertEqual(self.dispatch()['status'], 'running')

    def test_cancel_while_running_keeps_cancellation_even_if_process_returns(self):
        job = self.dispatch()
        def finish(*args, **kwargs):
            self.dispatch(action='cancel', task_id=job['id'])
            return 'late output', ''
        self.spawn.return_value.communicate.side_effect = finish
        self.spawn.return_value.returncode = 0
        self.execute()
        final = self.dispatch()
        self.assertEqual(final['status'], 'cancelled')
        self.assertIn('取消', final['result'])
        self.assertNotIn('late output', final['result'])
        self.assertIn('read-only', self.spawn.call_args.args[0])

    def test_timeout_never_returns_raw_codex_stream(self):
        self.dispatch()
        self.spawn.return_value.communicate.side_effect = [
            subprocess.TimeoutExpired('executor',300), (json.dumps({'trace':'private'}), '')]
        self.spawn.return_value.returncode = -1
        self.execute()
        final = self.dispatch()
        self.assertEqual(final['status'], 'timed_out')
        self.assertNotIn('private', final['result'])
        self.assertFalse(broker.RUNNING)

    def test_client_does_not_claim_nonexecution_after_lost_response(self):
        with patch.object(client, 'call', side_effect=TimeoutError()):
            reply = client.private_command('/codex 检查日志', 'key', broker.OWNER)
        self.assertIn('未确认', reply)
        self.assertNotIn('未执行', reply)
