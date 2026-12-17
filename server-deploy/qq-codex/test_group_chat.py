import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import group_chat as g


def event(**updates):
    e={'post_type':'message','message_type':'group','group_id':1000000004,
       'user_id':1000000001,'self_id':1000000002,'message_id':42,'time':1700000000,
       'message':[{'type':'text','data':{'text':'大家晚上好'}}]}
    e.update(updates)
    return e


class GroupTests(unittest.TestCase):
    def make_room(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        endpoints = {label: Mock() for label in g.ACCOUNTS}
        for endpoint in endpoints.values():
            endpoint.request.return_value = {'online': True}
        room = g.Room(directory.name, endpoints)
        self.addCleanup(room.close)
        room.members_safe = Mock(return_value=True)
        room.send = Mock()
        room.generate = Mock(return_value='收到。')
        return room

    def test_group_retrieval_once_for_both_without_echoing_either_input(self):
        room = self.make_room()
        room.data.record('old','user','小岛咖啡店，约在周五')
        items = [('q1','你们还记得小岛咖啡店吗',[]), ('q2','小岛咖啡店几点见',[])]
        for key, text, _ in items:
            room.data.record(key, 'user', text)
        with patch.object(room.data,'recall_archive',wraps=room.data.recall_archive) as archive, \
             patch.object(room.data,'recall',wraps=room.data.recall) as memory:
            room.process(items)
        self.assertEqual(room.generate.call_count, 2)
        archive.assert_called_once()
        memory.assert_called_once()
        for call in room.generate.call_args_list:
            self.assertIn('周五', call.kwargs['memory'])
            self.assertNotIn('几点见', call.kwargs['memory'])
            self.assertNotIn('还记得', call.kwargs['memory'])

    def test_offline_default_does_not_silence_unaddressed_round_or_steal_explicit_call(self):
        room = self.make_room()
        room.control.set('turn', 1)
        room.endpoints['harness'].request.return_value = {'online': False}
        room.process([('greeting','晚上好',[])])
        room.send.assert_called_once_with('codex','收到。',epoch='0')
        room.process([('direct','大肥鱼你在吗',[])])
        room.process([('tagged','你在吗',[g.ACCOUNTS['harness']])])
        self.assertEqual(room.send.call_count, 1)

    def test_failed_first_model_does_not_invent_a_previous_reply(self):
        room = self.make_room()
        room.generate.side_effect = [RuntimeError('model'), '收到。']
        room.process([('first','你们在吗',[])])
        self.assertNotIn('搭档', room.generate.call_args.args[2])
        room.send.assert_called_once_with('codex','收到。',epoch='0')

    def test_clear_during_final_account_check_cancels_before_send(self):
        room = self.make_room()
        del room.send  # Exercise the actual send path with a fake OneBot endpoint.
        endpoint = room.endpoints['harness']
        endpoint.verify_account.side_effect = lambda: room.invalidate(pause=False)
        room.process([('round','你们在吗',[])])
        self.assertEqual(room.generate.call_count, 1)
        self.assertEqual([c.args[0] for c in endpoint.request.call_args_list], ['get_status'])
        status = room.data.db.execute("SELECT status FROM messages WHERE event_key='round/harness'").fetchone()
        self.assertEqual(status, ('cancelled_before_send',))

    def test_reset_during_member_check_invalidates_round_before_call(self):
        room = self.make_room()
        def reset():
            room.control.set('epoch', 1)
            return True
        room.members_safe.side_effect = reset
        room.process([('old','你们在吗',[])])
        room.generate.assert_not_called()
        room.send.assert_not_called()

    def test_pause_while_reading_picture_prevents_chat_generation(self):
        room = self.make_room()
        def pause(*_):
            room.control.set('paused', 1)
            return '旧描述'
        room.pictures.describe = pause
        room.process([('old','你们看看这张图',[])])
        room.generate.assert_not_called()
        room.send.assert_not_called()

    def test_voice_uses_receiving_account_ids_once_and_never_replays(self):
        with tempfile.TemporaryDirectory() as td:
            room = g.Room(td, endpoints={'codex': Mock(), 'harness': Mock()})
            try:
                voice = {'real_seq': '100', 'time': int(time.time()),
                         'message': [{'type': 'record', 'data': {'file': 'sample.amr'}}]}
                room.members_safe = Mock(return_value=True)
                room.generate = Mock(return_value='听到了。')
                room.send = Mock()
                for endpoint in room.endpoints.values():
                    endpoint.request.return_value = {'online': True}
                self.assertFalse(room.admit(event(**{**voice, 'time': room.voice_since - 1})))
                self.assertFalse(room.admit(event(**voice, user_id=1000000003)))
                self.assertTrue(room.admit(event(**voice, message_seq=11)))
                self.assertFalse(room.admit(event(**voice, self_id=1000000003, message_id=84, message_seq=19)))
                key = room.pending[0][0]
                items, room.pending = room.pending, []
                with patch.object(g.group_voice, 'transcribe', return_value=('你们听得到吗', 'qq-group-offline-voice')) as stt:
                    room.process(items)
                stt.assert_called_once_with(room.endpoints,
                                            {'codex': (42, 'sample.amr'), 'harness': (84, 'sample.amr')})
                self.assertEqual(room.send.call_count, 2)
                self.assertEqual(room.data.db.execute(
                    'SELECT text,status,source FROM messages WHERE event_key=?', (key,)).fetchone(),
                    ('你们听得到吗', 'received', 'qq-group-offline-voice'))
                self.assertFalse(room.admit(event(**voice)))
            finally:
                room.close()

    def test_failed_voice_recognition_has_one_notice_and_no_model_call(self):
        with tempfile.TemporaryDirectory() as td:
            room = g.Room(td)
            try:
                room.members_safe = Mock(return_value=True)
                room.notice = Mock()
                room.generate = Mock()
                self.assertTrue(room.admit(event(time=int(time.time()), real_seq='99',
                                                 message=[{'type': 'record', 'data': {}}])))
                with patch.object(g.group_voice, 'transcribe', return_value=('', 'qq-group-voice')):
                    room.process(room.pending)
                room.notice.assert_called_once()
                room.generate.assert_not_called()
            finally:
                room.close()

    def test_only_owner_in_this_group_can_trigger(self):
        self.assertIsNotNone(g.parse_group(event()))
        for change in ({'user_id':1000000002},{'user_id':1000000003},{'user_id':9},
                       {'group_id':9},{'message_type':'private'},{'post_type':'message_sent'},
                       {'self_id':9},{'time':None}):
            self.assertIsNone(g.parse_group(event(**change)))

    def test_two_feeds_deduplicate_even_if_message_ids_differ(self):
        with tempfile.TemporaryDirectory() as td:
            room=g.Room(td)
            try:
                self.assertTrue(room.admit(event()))
                self.assertFalse(room.admit(event(self_id=1000000003,message_id=88)))
                self.assertEqual(len(room.pending),1)
            finally:room.close()

    def test_natural_replies_do_not_require_mentions_and_are_bounded(self):
        self.assertEqual(g.participants('晚上好',[],1),['harness','codex'])
        self.assertEqual(g.participants('晚上好',[],2),['harness'])
        self.assertEqual(len(g.participants('晚上好',[],3)),2)
        self.assertEqual(g.participants('你们觉得呢',[],4),['harness','codex'])
        self.assertEqual(g.participants('好困', ['1000000003'],1),['harness'])

    def test_deepseek_joins_every_unaddressed_round_with_codex_schedule_preserved(self):
        for turn in range(1, 13):
            chosen = g.participants('刚吃完饭', [], turn)
            self.assertEqual(chosen[0], 'harness')
            self.assertEqual('codex' in chosen, bool(turn % 2 or turn % 3 == 0))
            self.assertEqual(len(chosen), len(set(chosen)))
            self.assertLessEqual(len(chosen), 2)

    def test_explicit_addressing_takes_priority(self):
        for turn in range(1, 7):
            self.assertEqual(g.participants('小c你觉得呢', [], turn), ['codex'])
            self.assertEqual(g.participants('你觉得呢', [g.ACCOUNTS['codex']], turn), ['codex'])
            self.assertEqual(g.participants('大肥鱼你觉得呢', [], turn), ['harness'])
            self.assertEqual(set(g.participants('你们觉得呢', [], turn)), {'harness', 'codex'})

    def test_call_budget_survives_restart_and_no_duplicate_bot_turn(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'control.db';c=g.Control(path)
            self.assertIsNotNone(c.reserve('r','codex',1000))
            self.assertIsNone(c.reserve('r','codex',1000))
            self.assertIsNotNone(c.reserve('r','harness',1000))
            self.assertIsNone(c.reserve('r','third',1000))
            for n in range(4):self.assertIsNotNone(c.reserve(str(n),'codex',1000))
            c.close();c=g.Control(path)
            try:self.assertIsNone(c.reserve('new','codex',1001))
            finally:c.close()

    def test_codex_product_mention_does_not_delay_addressed_deepseek(self):
        for turn in range(1, 7):
            self.assertEqual(g.participants('大肥鱼帮我检查服务器上的codex', [], turn),
                             ['harness', 'codex'])

    def test_one_failed_participant_does_not_block_its_peer(self):
        for failing, succeeding in [('harness', 'codex'), ('codex', 'harness')]:
            with self.subTest(failing=failing), tempfile.TemporaryDirectory() as td:
                endpoint = Mock(); endpoint.request.return_value = {'online': True}
                room = g.Room(td, endpoints={'codex': endpoint, 'harness': endpoint})
                try:
                    room.members_safe = Mock(return_value=True)
                    def generate(label, *args, **kwargs):
                        if label == failing:
                            raise RuntimeError('unavailable')
                        return '我来接。'
                    room.generate = Mock(side_effect=generate)
                    room.send = Mock()
                    with patch.object(g, 'participants', return_value=[failing, succeeding]):
                        room.process([('owner/failure', '你们聊聊', [])])
                    room.send.assert_called_once_with(succeeding, '我来接。', epoch='0')
                    self.assertEqual(room.generate.call_count, 2)
                finally:
                    room.close()

    def test_hourly_and_rolling_daily_caps(self):
        with tempfile.TemporaryDirectory() as td:
            c=g.Control(Path(td)/'control.db')
            try:
                with c.db:
                    c.db.executemany('insert into calls(at,round,bot,status) values(?,?,?,?)',[(1000,str(i),'codex','failed') for i in range(60)])
                self.assertIsNone(c.reserve('blocked','harness',2000))
                with c.db:
                    c.db.executemany('insert into calls(at,round,bot,status) values(?,?,?,?)',[(1000,'d'+str(i),'codex','sent') for i in range(240)])
                self.assertIsNone(c.reserve('dayblocked','harness',10000))
                self.assertIsNotNone(c.reserve('nextday','harness',90000))
            finally:c.close()

    def test_pause_blocks_generation_and_resume_does_not_replay(self):
        with tempfile.TemporaryDirectory() as td:
            room=g.Room(td)
            try:
                room.admit(event())
                room.admit(event(message_id=43,time=1700000001,message=[{'type':'text','data':{'text':'暂停群聊'}}]))
                self.assertEqual(room.pending,[])
                self.assertEqual(room.control.get('paused'),'1')
                self.assertIsNone(room.control.reserve('r','codex'))
                room.admit(event(message_id=44,time=1700000002,message=[{'type':'text','data':{'text':'继续群聊'}}]))
                self.assertEqual(room.control.get('paused'),'0')
                self.assertEqual(room.pending,[])
            finally:room.close()

    def test_bot_messages_cannot_open_more_work_after_two_replies(self):
        with tempfile.TemporaryDirectory() as td:
            endpoint=Mock();endpoint.request.return_value={'online':True}
            room=g.Room(td,endpoints={'codex':endpoint,'harness':endpoint})
            try:
                room.members_safe=Mock(return_value=True)
                room.generate=Mock(return_value='收到。');room.send=Mock()
                room.process([('owner/test','你们互相聊一句',[])])
                self.assertEqual(room.generate.call_count,2)
                self.assertEqual(room.send.call_count,2)
                for bot in (1000000002,1000000003):self.assertFalse(room.admit(event(user_id=bot)))
                self.assertEqual(room.pending,[])
            finally:room.close()

    def test_pause_then_resume_during_generation_cancels_old_reply(self):
        with tempfile.TemporaryDirectory() as td:
            endpoint=Mock();endpoint.request.return_value={'online':True}
            room=g.Room(td,endpoints={'codex':endpoint,'harness':endpoint})
            try:
                room.members_safe=Mock(return_value=True)
                def reply(*a,**kw):
                    room.control.set('epoch',1)
                    return 'obsolete'
                room.generate=Mock(side_effect=reply);room.send=Mock()
                room.process([('owner/test','你们聊聊',[])])
                room.send.assert_not_called()
                self.assertEqual(room.generate.call_count,1)
            finally:room.close()

    def test_group_destination_cannot_be_changed_by_model(self):
        with tempfile.TemporaryDirectory() as td:
            endpoint=Mock();room=g.Room(td,endpoints={'codex':endpoint})
            try:
                room.members_safe=Mock(return_value=True)
                room.send('codex','[CQ:at,qq=42]')
                action,payload=endpoint.request.call_args.args
                self.assertEqual(action,'send_group_msg')
                self.assertEqual(payload['group_id'],1000000004)
                self.assertEqual(payload['message'][0]['type'],'text')
            finally:room.close()

    def test_private_retrieval_not_used_when_room_has_extra_member(self):
        with tempfile.TemporaryDirectory() as td:
            endpoint=Mock();endpoint.request.return_value=[{'user_id':v} for v in (1000000001,1000000002,1000000003,42)]
            room=g.Room(td,endpoints={'codex':endpoint})
            try:
                room.generate=Mock();room.send=Mock()
                room.process([('test','大家好',[])])
                room.generate.assert_not_called()
                room.send.assert_not_called()
            finally:room.close()

    def test_new_human_message_preempts_second_bot(self):
        with tempfile.TemporaryDirectory() as td:
            endpoint=Mock();endpoint.request.return_value={'online':True}
            room=g.Room(td,endpoints={'codex':endpoint,'harness':endpoint})
            try:
                room.members_safe=Mock(return_value=True)
                room.generate=Mock(return_value='ok')
                room.send=Mock(side_effect=lambda *a,**kw:room.pending.append(('new','新话题',[])))
                room.process([('owner/test','你们聊聊',[])])
                self.assertEqual(room.generate.call_count,1)
                self.assertEqual(len(room.pending),1)
            finally:room.close()

    def test_group_uses_only_group_memory_not_either_private_archive(self):
        with tempfile.TemporaryDirectory() as td:
            roots={k:Path(td)/k for k in g.ACCOUNTS}
            for label,content in [('codex','咖啡店约在明天见'),('harness','咖啡店约在下周见')]:
                d=g.Data(roots[label],g.ACCOUNTS[label]);d.record('one','user',content);d.close()
            room=g.Room(Path(td)/'room')
            try:
                room.data.add_memory('群里约在小岛咖啡店见', 'group-one')
                with patch.dict(g.PRIVATE,roots),patch.object(g,'model_reply',return_value='ok') as model:
                    room.generate('codex',[],'只接一句',query='查一下咖啡店')
                    memory=model.call_args.kwargs['memory']
                    self.assertIn('小岛',memory)
                    self.assertNotIn('明天',memory)
                    self.assertNotIn('下周',memory)
                    self.assertEqual(model.call_args.kwargs['channel'],'group')
                    self.assertEqual(model.call_args.kwargs['search_query'], '查一下咖啡店')
            finally:room.close()

    def test_group_cannot_execute_private_export_commands(self):
        with tempfile.TemporaryDirectory() as td:
            room=g.Room(td)
            try:
                room.notice=Mock()
                room.admit(event(message=[{'type':'text','data':{'text':'/导出 Harness md'}}]))
                self.assertEqual(room.pending,[])
                self.assertIn('私聊',room.notice.call_args.args[0])
                self.assertFalse((Path(td)/'records/exports').exists())
            finally:room.close()


if __name__=='__main__':unittest.main()
