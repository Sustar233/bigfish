import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from smallc_login import Client, after_login, prepare, fresh_image, verify


class LoginTests(unittest.TestCase):
    def test_verified_session_required_even_when_qq_says_online(self):
        client = Client.__new__(Client)
        client.config = {'onebot_url': 'http://127.0.0.1:13001', 'bot_qq': '1000000002', 'onebot_token': 'test'}
        client.api = Mock(side_effect=AssertionError('Unexpected WebUI request'))
        for code, account, expected in [(0, 1000000002, 'online'), (0, 1000000003, 'wrong_account'),
                                        (1, 1000000002, 'initializing'), (0, None, 'initializing')]:
            client.post = Mock(side_effect=[{'retcode': 0, 'data': {'online': True, 'good': True}},
                                            {'retcode': code, 'data': {'user_id': account}}])
            self.assertEqual(client.state()['status'], expected)

    def test_only_verified_login_releases_qq_gate_and_preserves_model_outage(self):
        self.enterContext(patch.object(sys, 'path', [str(Path(__file__).parent/'standby'), *sys.path]))
        heartbeat = Mock(return_value=True)
        self.enterContext(patch.dict(sys.modules, reconnect_push=Mock(heartbeat=heartbeat)))
        import standby
        with tempfile.TemporaryDirectory() as tmp, patch.object(standby, 'STATE', Path(tmp)/'state.db'):
            state = standby.State()
            state.health(False, 2)
            state.failed('quota')
            for status, verified in [('wrong_account', False), ('online', False), ('online', 'true'),
                                     ('initializing', True)]:
                after_login({'status': status, 'expected_account': verified})
            heartbeat.assert_not_called()
            self.assertEqual(standby.mode(state), 'qq')
            result = {'status': 'online', 'expected_account': True}
            after_login(result)
            heartbeat.assert_called_once_with(True)
            self.assertTrue(result['qq_standby_cleared'])
            self.assertEqual(standby.mode(state), 'model')
            self.assertEqual(state.read()['model_out'], 'quota')

    def test_online_wrong_account_and_phone_confirmation_never_refresh(self):
        for state in ('online', 'wrong_account', 'confirm_on_phone', 'initializing', 'verification_in_progress'):
            client = Mock()
            client.state.return_value = {'status': state}
            self.assertEqual(prepare(client)['status'], state)
            client.api.assert_not_called()

    def test_refresh_once_and_require_new_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'qr.png'
            p.write_bytes(b'\x89PNG\r\n\x1a\nold')
            old = time.time() - 90
            os.utime(p, (old, old))
            client = Mock()
            client.state.return_value = {'status': 'offline'}
            def refresh(action):
                self.assertEqual(action, 'QQLogin/RefreshQRcode')
                p.write_bytes(b'\x89PNG\r\n\x1a\nnew')
                now = time.time() - 1
                os.utime(p, (now, now))
                return {'code': 0}
            client.api.side_effect = refresh
            self.assertEqual(prepare(client, p, wait=0)['status'], 'scan_qr')
            self.assertEqual(client.api.call_count, 1)

    def test_old_or_invalid_image_is_not_shown(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'qr.png'
            p.write_bytes(b'\x89PNG\r\n\x1a\nold')
            old = time.time() - 90
            os.utime(p, (old, old))
            self.assertIsNone(fresh_image(p))
            client = Mock()
            client.state.return_value = {'status': 'offline'}
            client.api.return_value = {'code': 0}
            self.assertEqual(prepare(client, p, wait=0)['status'], 'qr_pending')
            p.write_bytes(b'not an image')
            self.assertIsNone(fresh_image(p))

    def test_failed_refresh_does_not_fall_back_to_old_qr(self):
        client = Mock()
        client.state.return_value = {'status': 'offline'}
        client.api.return_value = {'code': -1}
        self.assertEqual(prepare(client, Path('missing-file'), wait=0)['status'], 'refresh_failed')

    def test_verify_only_reads_state(self):
        client = Mock()
        client.state.return_value = {'status': 'online', 'expected_account': True}
        self.assertTrue(verify(client, 0)['expected_account'])
        client.api.assert_not_called()


if __name__ == '__main__':
    unittest.main()
