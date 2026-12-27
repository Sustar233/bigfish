import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import qq_notify as notify


class NotificationTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(tmp)
        for label, (_, url) in notify.ENDPOINTS.items():
            self.write(label, {'owner_qq': '1000000001', 'onebot_token': 'fixture', 'onebot_url': url,
                               'bot_qq': '1000000002' if label == 'codex' else '1000000003'})

    def write(self, label, config):
        path = self.home/notify.ENDPOINTS[label][0]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config))

    def test_accounts_must_agree_and_match_their_own_endpoint(self):
        owner, bots = notify.identities(self.home)
        self.assertEqual(owner, '1000000001')
        self.assertEqual(bots, {'codex':'1000000002', 'harness':'1000000003'})
        valid = notify.config_for('harness', self.home)
        for changed in ({'owner_qq':'1000000004'}, {'bot_qq':bots['codex']}, {'onebot_token':''},
                        {'onebot_url':'http://127.0.0.1:13001'}, {'owner_qq':'1.2'}, {'bot_qq':owner}):
            self.write('harness', valid | changed)
            with self.assertRaises(ValueError):
                notify.identities(self.home)

    def test_refuses_config_drift_wrong_session_and_uncertain_receipt(self):
        cfg = notify.config_for('codex', self.home)
        with patch.object(notify, 'config_for', return_value=cfg):
            with self.assertRaises(ValueError):
                notify.QQ(expected=(cfg['owner_qq'], '1000000003'))
            with self.assertRaises(ValueError):
                notify.QQ()  # both configs unexpectedly identify the same bot
            client = notify.QQ(expected=(cfg['owner_qq'], cfg['bot_qq']))
        with patch.object(client, 'request', side_effect=[
                {'online':True, 'good':True}, {'user_id':'1000000003'},
                {'online':True, 'good':True}, {'user_id':cfg['bot_qq']}, {}]) as request:
            self.assertFalse(client.ready())
            with self.assertRaisesRegex(ValueError, 'verified'):
                client.send('test')
            self.assertEqual(request.call_count, 2)
            self.assertTrue(client.ready())
            with self.assertRaisesRegex(ValueError, 'receipt'):
                client.send('test')
            with self.assertRaisesRegex(ValueError, 'verified'):
                client.send('test')
            self.assertEqual(request.call_args.args[1]['user_id'], 1000000001)
            self.assertEqual(request.call_count, 5)
