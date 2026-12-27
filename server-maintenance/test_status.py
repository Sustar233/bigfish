import json
import subprocess
import unittest
from unittest.mock import Mock, patch

import status


class StatusTests(unittest.TestCase):
    def test_registry_has_no_duplicates_and_includes_each_unit_template(self):
        features = json.loads((status.ROOT/'services.json').read_text(encoding='utf-8'))['features']
        units = [unit for feature in features for unit in feature['units']]
        self.assertEqual(len(features), len({feature['id'] for feature in features}))
        self.assertEqual(len(units), len(set(units)))
        for feature in features:
            if 'docs' in feature:
                self.assertTrue((status.ROOT/feature['docs']).is_file(), feature['id'])
        for name in ('qq-owner-ops.service','qq-reminders.service','qq-image-generation.service',
                     'qq-reconnect-catchup.service','qq-reconnect-catchup.path','cosyvoice-xiaoc.socket',
                     'cosyvoice-xiaoc.service','cosyvoice-feiyu.socket','cosyvoice-feiyu.service'):
            self.assertIn(name, units)

    def test_one_read_preserves_valid_metadata_on_partial_failure(self):
        features = [{'units':['a.service','b.timer']}, {'units':['alias.service','absent.service']}]
        output = ('Id=b.timer\nActiveState=active\n\n'
                  'Id=a.service\nNames=a.service alias.service\nResult=success\nEnvironment=secret\n')
        with patch.object(subprocess,'run',return_value=Mock(stdout=output,returncode=1)) as run:
            states = status.unit_status(features)
        run.assert_called_once()
        self.assertEqual(list(states), ['a.service','b.timer','alias.service','absent.service'])
        self.assertEqual(states['a.service'], {'Id':'a.service','Result':'success'})
        self.assertEqual(states['alias.service'], states['a.service'])
        self.assertEqual(states['b.timer']['ActiveState'], 'active')
        self.assertEqual(states['absent.service']['error_type'], 'NoUnitStatus')
        with patch.object(subprocess, 'run', side_effect=subprocess.TimeoutExpired('systemctl',12)):
            self.assertEqual(status.unit_status(features)['b.timer']['error_type'], 'TimeoutExpired')

    def test_wrong_account_or_transport_error_never_looks_ready(self):
        with patch('qq_notify.QQ') as client:
            client.return_value.login_state.side_effect = ['wrong_account', OSError('sensitive detail')]
            first, second = status.accounts()
        self.assertFalse(first['online'])
        self.assertEqual(first['status'],'wrong_account')
        self.assertEqual(second['status'],'unknown')
        self.assertNotIn('sensitive', str(second))
