from datetime import datetime
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

import today


class TodayTest(unittest.TestCase):
    def test_orders_are_grouped_with_actionable_numbers_and_no_other_account_data(self):
        from image_batch import enqueue
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = home/'server-maintenance/images/.private/jobs.sqlite3'
        path.parent.mkdir(parents=True)
        first, second, other = 'a'*16, 'b'*16, 'c'*16
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE jobs(id TEXT PRIMARY KEY,bot,event_key,prompt,status,created,
                        updated,kind,source_message_id,UNIQUE(bot,event_key))""")
            enqueue(db, first, 'one', 'first', '画三张小猫', 100, 'generate', None)
            db.execute("UPDATE jobs SET status='sent' WHERE id=?", (first,))
            enqueue(db, second, 'one', 'second', '画五张小狗', 200, 'generate', None)
            enqueue(db, other, 'two', 'third', '画三张猪', 300, 'generate', None)
        summary = today.tasks(home,'one')
        self.assertEqual(len(summary.splitlines()), 2)
        self.assertIn(f'画单 {first}，已发 1/3 张，排队中 2 张', summary)
        self.assertIn(f'/取消生图 {second}', summary)
        self.assertNotIn(other, summary)
        self.assertNotIn('小猫', summary)

    def test_reminder_summary_excludes_other_accounts_details_and_model_facts(self):
        from qq_notify import ENDPOINTS
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        now = datetime.fromisoformat('2026-12-27T23:00:00+08:00')
        for label, (name, url) in ENDPOINTS.items():
            path = home/name
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'owner_qq':'1000000001','onebot_url':url,'onebot_token':'test',
                                        'bot_qq':'1000000002' if label=='codex' else '1000000003'}))
        path = home/'qq-reminders/data/reminders.sqlite3'
        path.parent.mkdir(parents=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE reminders(bot TEXT,next_fire REAL,state TEXT,message TEXT)')
            rows = [('smallc',-1,'active'),('smallc',-5,'needs_review'),('smallc',1,'cancelled'),
                    ('smallc',300,'active'),('smallc',3600,'active'),('harness',3600,'active')]
            db.executemany('INSERT INTO reminders VALUES(?,?,?,?)',
                           ((bot,now.timestamp()+dt,state,'不公开的内容') for bot,dt,state in rows))
        small = today.overview('1000000002', home, now)
        big = today.overview('1000000003', home, now)
        for expected in ('今天还有 1 条','下一条 23:05','1 条到期待发','1 条送达待核对'):
            self.assertIn(expected, small)
            self.assertNotIn(expected, big)
        self.assertIn('下一条 12月28日 00:00', big)
        self.assertNotIn('不公开的内容', small + big)
        self.assertIn('未绑定', today.reminders(home, 'unknown', now))
        self.assertNotIn('提醒', str(today.conversation_facts(('day',), '1000000002', home, now)))

    def test_spoken_requests_and_casual_chat(self):
        for text, expected in [('小c，今天有什么值得看？', ('reading',)),
                               ('早上出门要带伞吗？', ('weather',)),
                               ('刚才那张图画好了没呀', ('picture',)),
                               ('说说今天的天气和新闻', ('weather','news')),
                               ('今天好累，陪我聊会儿', ()), ('我今天逃了节课', ()),
                               ('你会不会想我呀', ()), ('/今日', ())]:
            with self.subTest(text=text):
                self.assertEqual(today.topics_for(text), expected)

    def test_empty_host_does_not_create_sources(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            text = today.overview('one', home)
            self.assertIn('【长沙天气】', text)
            self.assertEqual(list(home.iterdir()), [])

    def test_dates_receipts_and_account_scope(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            day = '2026-11-20'
            now = datetime.fromisoformat(day + 'T08:10:00+08:00')
            def database(rel, script):
                path = home/rel
                path.parent.mkdir(parents=True)
                db = sqlite3.connect(path)
                try:
                    db.executescript(script)
                finally:
                    db.close()
            database('server-maintenance/weather/.private/weather.sqlite3',
                     "CREATE TABLE forecasts(day,updated,body); INSERT INTO forecasts VALUES('2026-11-19','','昨日天气');")
            database('server-maintenance/news/.private/news.sqlite3', """
                CREATE TABLE outbox(kind,status,message_id,dedup,sent);
                INSERT INTO outbox VALUES('digest','sent','1','digest:2026-11-19',100);
                INSERT INTO outbox VALUES('digest','queued',NULL,'digest:2026-11-20',200);
                CREATE TABLE digest_items(day,position,payload);
                INSERT INTO digest_items VALUES('2026-11-19',1,'{"title":"已发标题"}');
                INSERT INTO digest_items VALUES('2026-11-20',1,'{"title":"草稿标题"}');
            """)
            database('server-maintenance/images/.private/jobs.sqlite3', """
                CREATE TABLE jobs(bot,id,status,updated,event_key,created);
                INSERT INTO jobs VALUES('one','ownjob','uncertain',100,'first',100);
                INSERT INTO jobs VALUES('two','otherjob','queued',200,'second',200);
            """)
            root = home/'dailyZhihu/output'
            root.mkdir(parents=True)
            (root/'server-status.json').write_text(json.dumps(dict(
                date=day, status='sent', email_sent=True, completed_at=now.isoformat())))
            (root/'digest.json').write_text(json.dumps(dict(fetched_at=day,items=[dict(title_zh='今日精读')])))
            text = today.overview('one', home, now)
            facts = today.conversation_facts(('picture',), 'one', home, now)
            self.assertEqual(set(facts), {'本账号绘图进度'})
            self.assertIn('送达情况待确认', facts['本账号绘图进度'])
            self.assertEqual(set(today.conversation_facts(('reading',), 'one', home, now)),
                             {'当日知乎精读','最近已送达的新闻晚报'})
            for expected in ('还没有存档', '今日精读', '已发标题', 'ownjob'):
                self.assertIn(expected, text)
            for hidden in ('昨日天气', '草稿标题', 'otherj'):
                self.assertNotIn(hidden, text)
