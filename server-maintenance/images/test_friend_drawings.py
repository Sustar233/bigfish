from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock

from friend_chat import FriendDrawings
from image_service import Service


class FriendDrawingsTest(unittest.TestCase):
    def test_slow_generator_does_not_block_status_cancel_or_another_friend(self):
        bot = '1000000002'
        start, release, stop, sent = [threading.Event() for _ in range(4)]
        def slow(*args, **kwargs):
            start.set()
            if not release.wait(5):
                raise TimeoutError
            return b'\x89PNG\r\n\x1a\n' + bytes(200)
        def send(*args):
            sent.set()
            return {'message_id':1}
        with tempfile.TemporaryDirectory() as tmp:
            def create(user):
                service = Service(Path(tmp)/user, generator=slow)
                service.ready = Mock()
                service.request = Mock(side_effect=send)
                return service
            drawings = FriendDrawings(create, Mock())
            worker = threading.Thread(target=drawings.work, args=(stop,), daemon=True)
            with drawings.queue_for('alice') as first:
                order = first.submit(bot, '1', '画三张鱼')['id']
            worker.start()
            try:
                self.assertTrue(start.wait(2))
                with drawings.queue_for('bob') as other:
                    self.assertIsNone(other.latest(bot))
                    self.assertEqual(other.cancel(bot, order)['cancelled'], 0)
                with drawings.queue_for('alice') as current:
                    self.assertIs(current, first)
                    self.assertIn('生成中 1 张', current.latest(bot)['progress'])
                    self.assertEqual(current.cancel(bot, order)['cancelled'], 2)
                release.set()
                self.assertTrue(sent.wait(2))
            finally:
                stop.set()
                release.set()
                drawings.wake.set()
                worker.join(3)
            self.assertFalse(worker.is_alive())
            first.request.assert_called_once()
            self.assertIn('已发 1/3 张', first.latest(bot)['progress'])
            drawings.log.assert_not_called()
