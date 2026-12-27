import json
import sqlite3
import unittest
from unittest.mock import Mock, patch
import qq_incidents as q


class Incidents(unittest.TestCase):
    def test_transition(self):
        db = sqlite3.connect(':memory:')
        q.setup(db)
        e = q.event('2026-12-20T01:03:45.000Z KickedOffLine 登录已失效 code=15 PRIVATE')
        self.assertEqual(e[1:], (['expired','kick'], ['15']))
        self.assertIsNone(q.event('2026-12-20T01:03:45.000Z PRIVATE'))
        helper = Mock()
        with patch.dict('sys.modules', qq_maintenance=helper), patch.object(q.sys,'path',list(q.sys.path)):
            for t in range(1000,1800,60):
                for bot in q.BOTS:
                    q.record(db,bot,t,'ready' if t<1400 else 'unavailable',{'events':[e]})
                q.notify(db,t)
        helper.mail.assert_called_once()
        rows = db.execute('select duration,report from incident').fetchall()
        self.assertEqual(len(rows),2)
        for duration, report in rows:
            self.assertEqual(duration,360)
            self.assertGreaterEqual(len(json.loads(report)),11)
            self.assertNotIn('PRIVATE',report)

    def test_initial_offline(self):
        db = sqlite3.connect(':memory:')
        q.setup(db)
        q.record(db,'codex',1000,'unavailable',{})
        self.assertFalse(db.execute('select * from incident').fetchall())
