import unittest
from mobile_access import prepare

CONFIG = '''https://192.0.2.10:13600 {
\thandle /home {
\t\treverse_proxy 127.0.0.1:13220
\t}
\thandle /home/* {
\t\treverse_proxy 127.0.0.1:13220
\t}
    handle /auth* { reverse_proxy 127.0.0.1:8080 }
}'''
UNIT = 'Environment=HOME_ORIGIN=https://192.0.2.10:13600\n'


class MobileAccessTests(unittest.TestCase):
    def test_standard_https_and_safe_origin(self):
        config, unit, html, origin = prepare(CONFIG,UNIT,'https://192.0.2.10:13600/home/')
        self.assertEqual(origin,'https://192.0.2.10')
        self.assertEqual(unit,'Environment=HOME_ORIGIN=https://192.0.2.10\n')
        self.assertEqual(html,origin+'/home/')
        self.assertIn('redir https://192.0.2.10{uri} 308',config)
        self.assertIn('header_up X-Forwarded-Host {http.request.hostport}',config)
        self.assertIn('respond "Not Found" 404',config)
        self.assertIn('https://192.0.2.10:13600',config)

    def test_idempotent(self):
        config, unit, page, origin = prepare(CONFIG,UNIT,'home')
        self.assertEqual(prepare(config,unit,page),(config,unit,page,origin))

    def test_refuses_unknown_config(self):
        with self.assertRaises(ValueError):
            prepare(CONFIG.replace('13220','9999'),UNIT,'home')
        with self.assertRaises(ValueError):
            prepare(CONFIG,'wrong unit','home')


if __name__ == '__main__':
    unittest.main()
