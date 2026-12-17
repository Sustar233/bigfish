import io
import threading
import unittest
from unittest.mock import Mock, patch

import onebot_events as feed


class EventsTests(unittest.TestCase):
    def parse(self, raw):
        self.invalid = Mock()
        return list(feed.events(io.BytesIO(raw), threading.Event(), self.invalid))

    def test_multiline_comments_utf8_and_incomplete_eof(self):
        raw = ':keepalive\r\nevent: message\r\ndata: {"text":\r\ndata: "你好"}\r\n\r\ndata: {"unfinished":1}\n'
        self.assertEqual(self.parse(raw.encode()), [{'text': '你好'}])
        self.invalid.assert_not_called()

    def test_invalid_frames_do_not_disconnect_or_consume_next_message(self):
        raw = b'data: \xff\n\ndata: [1]\n\ndata: {bad}\n\ndata: {"ok":true}\n\n'
        self.assertEqual(self.parse(raw), [{'ok': True}])
        self.assertEqual(self.invalid.call_count, 3)

    def test_byte_limit_includes_empty_fragments_and_discards_remaining_data(self):
        with patch.object(feed,'EVENT_LIMIT',16):
            raw = b'data:\n'*17 + b'data: {"wrong":1}\n\ndata: {"ok":2}\n\n'
            self.assertEqual(self.parse(raw), [{'ok': 2}])
            self.invalid.assert_called_once()
        with self.assertRaises(ValueError):
            self.parse(b'x'*feed.LINE_LIMIT)

    def test_bad_message_shape_or_nonfinite_timestamp_is_rejected(self):
        event = {'message_id': 1, 'time': 123, 'message': [{'type':'text','data':{'text':'ok'}}]}
        self.assertTrue(feed.valid_message(event))
        for changes in ({'time':float('inf')}, {'time':float('nan')}, {'message':[None]},
                        {'message':[{'type':'text','data':None}]}, {'message_id':[]}):
            self.assertFalse(feed.valid_message({**event, **changes}))

    def test_reverify_backoff_and_reset_after_stable_connection(self):
        endpoint, log, admit = Mock(), Mock(), Mock()
        endpoint.verify_account.side_effect = [RuntimeError(), None, None, None]
        endpoint.request.side_effect = [io.BytesIO(b''), io.BytesIO(b'data: {}\n\n'), io.BytesIO(b'')]
        stop = threading.Event()
        waits = []
        def wait(delay):
            waits.append(delay)
            if len(waits) == 4:
                stop.set()
        with patch.object(stop, 'wait', wait), patch.object(feed.time, 'monotonic', side_effect=[0,1,2,34,35,36]):
            feed.listen(endpoint, stop, admit, log, bot='codex')
        self.assertEqual(waits, [5,10,5,10])
        self.assertEqual(endpoint.request.call_count, 3)
        self.assertEqual(endpoint.verify_account.call_count, 4)
        admit.assert_called_once_with({})
