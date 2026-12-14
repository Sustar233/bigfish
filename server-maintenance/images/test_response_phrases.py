import unittest
from response_phrases import BANK, phrase


class ResponseTests(unittest.TestCase):
    def test_repeated_requests_vary_without_changing_failure_category(self):
        for category in BANK:
            replies = [phrase(category, 'same-friend') for _ in range(8)]
            self.assertTrue(all(a != b for a, b in zip(replies, replies[1:])))
        for text in BANK['network']:
            self.assertIn('可能', text)
            self.assertNotIn('拒画', text)
        for text in BANK['unavailable']:
            self.assertNotIn('网络', text)
            self.assertNotIn('拒画', text)

    def test_conversations_have_independent_reply_state(self):
        self.assertEqual(phrase('generate', 'friend-a'), phrase('generate', 'friend-b'))
        second = phrase('generate', 'friend-a')
        self.assertEqual(second, phrase('generate', 'friend-b'))

    def test_unknown_failure_keeps_explicit_fallback(self):
        self.assertEqual(phrase('new-code', 'x', fallback='原因未知。'), '原因未知。')


if __name__ == '__main__':
    unittest.main()
