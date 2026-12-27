import inspect
import json
import sys
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock,patch
import standby
import bridge
import group_chat as group
import qq_maintenance as health


class StandbyRoutes(unittest.TestCase):
    @unittest.skipUnless('sync_health' in inspect.getsource(health.health),'requires assembled standby maintenance')
    def test_harness_gate_precedes_voice_drawings_and_private_mode_in_both_orders(self):
        import install_patch
        import patch_standby
        import patch_voice_image
        from install import patched_sources
        anchor = '        // Route commands before media/quote expansion.\n'
        router = '        if (await routePrivateMode(inbound, this.ctx)) return;\n'
        for order in (router + anchor, anchor + router):
            plugin = '    async processInbound(inbound) {\n' + order + '    }\n'
            plugin = patch_voice_image.patch_dafeiyu(install_patch.patch_harness(plugin))
            plugin = patch_standby.harness(plugin)
            small, plugin, room = patched_sources(inspect.getsource(bridge), plugin, inspect.getsource(group))
            compile(small, 'assembled_bridge.py', 'exec')
            compile(room, 'assembled_group.py', 'exec')
            gate = plugin.index('const standbyReply')
            self.assertLess(plugin.index("homePaused('"), gate)
            self.assertEqual(plugin.count('routePrivateMode.recover('), 1)
            for entry in (router, 'const voiceImageReply', 'const imageReply'):
                self.assertLess(gate, plugin.index(entry))

    @unittest.skipUnless('sync_health' in inspect.getsource(health.health),'requires assembled standby maintenance')
    def test_verified_shortcut_resumes_qq_only_and_notifies_once(self):
        import smallc_login
        import smallc_health_notice
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, 'path', list(sys.path)), \
                patch.object(sys, 'argv', ['smallc_login.py','--mode','verify','--wait','0']), \
                patch.object(standby, 'STATE', Path(tmp)/'standby.db'), \
                patch.object(smallc_login, 'Client') as client, patch('builtins.print') as output, \
                patch('reconnect_push.heartbeat', return_value=True) as schedule:
            client.return_value.config = {'bot_qq':'1000000002'}
            client.return_value.state.return_value = {'status':'online','expected_account':True}
            state = standby.State()
            state.health(False, 2)
            state.failed('quota')
            smallc_login.main()
            client.return_value.api.assert_not_called()
            schedule.assert_called_once_with(True)
            self.assertTrue(json.loads(output.call_args.args[0])['qq_standby_cleared'])
            self.assertEqual(standby.mode(state),'model')
            api = Mock(return_value={'message_id':1})
            smallc_health_notice.notify(api,True,pending=Path(tmp)/'offer',owner='1000000001')
            api.assert_called_once()
            self.assertIn('继续值班',api.call_args.args[2]['message'][0]['data']['text'])

    @unittest.skipUnless('group_reception' in inspect.getsource(group.Room.admit),'requires deployed standby room')
    def test_group_owner_can_still_pause_and_resume_during_standby(self):
        with tempfile.TemporaryDirectory() as tmp:
            room = group.Room(Path(tmp)/'room')
            state = standby.State(Path(tmp)/'state.sqlite3')
            state.health(False, 2)
            room.notice = Mock()
            room.send = Mock()
            room.members_safe = Mock(return_value=True)
            def admit(index, text):
                return room.admit({'post_type':'message','message_type':'group','group_id':group.GROUP,
                    'user_id':group.OWNER,'self_id':group.ACCOUNTS['harness'],'message_id':index,
                    'time':1700000000+index,'message':[{'type':'text','data':{'text':text}}]})
            try:
                with patch.object(standby,'State',return_value=state), patch.object(group,'handle_group_qzone') as like:
                    self.assertTrue(admit(1, '暂停群聊'))
                    self.assertEqual(room.control.get('paused'), '1')
                    self.assertTrue(admit(2, '/空间点赞'))
                    room.send.assert_not_called()
                    self.assertTrue(admit(3, '继续群聊'))
                    self.assertEqual(room.control.get('paused'), '0')
                    self.assertTrue(admit(4, '/空间点赞'))
                    room.send.assert_called_once()
                    like.assert_not_called()
            finally:
                room.close()

    @unittest.skipUnless('sync_health' in inspect.getsource(health.health),'requires deployed standby maintenance')
    def test_polling_and_group_voice_respect_qq_and_model_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            state=standby.State(root/'state.sqlite3')
            room=group.Room(root/'room')
            room.members_safe=Mock(return_value=True)
            room.send=Mock()
            room.generate=Mock(side_effect=AssertionError('standby used a model'))
            room.transcribe_round=Mock(return_value=[('v','你们帮我画一张猫',[])])
            def poll(ready):
                with patch.object(health,'ROOT',root),patch.object(health,'onebot_health',
                     side_effect=lambda label,account: 'ready' if ready or label=='harness' else 'offline'), \
                     patch.object(health.subprocess,'check_output',return_value=''), \
                     patch('reconnect_push.heartbeat'),patch('smallc_health_notice.notify'):
                    health.health()
            try:
                with patch.object(standby,'State',return_value=state),patch.object(standby,'launch_probe'):
                    poll(False)
                    self.assertIsNone(standby.mode(state))
                    state.failed('quota')
                    poll(False)
                    self.assertEqual(standby.mode(state),'qq')
                    room.process([('v','',[],{})])
                    self.assertEqual(room.send.call_args.args[0],'harness')
                    room.generate.assert_not_called()
                    poll(True)
                    self.assertEqual(standby.mode(state),'model')
                    state.clear_model()
                    self.assertIsNone(standby.mode(state))
            finally:
                room.close()
    @unittest.skipUnless('standby_reply' in inspect.getsource(bridge.Bridge.work),'requires deployed standby bridge')
    def test_smallc_worker_blocks_commands_media_and_models(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=standby.State(Path(tmp)/'state.sqlite3');state.failed('quota')
            for text in ['/生图 小猪','/提醒 18点吃饭','/空间点赞','你好']:
                b=object.__new__(bridge.Bridge);b.stop=threading.Event();b.tasks=queue.Queue();b.tasks.put(('fixture',text))
                b.media_inputs={};b.config={'owner_qq':'1000000001','bot_qq':'1000000002'};b.store=Mock()
                b.media=Mock();b.media.deliver.return_value=[];b.media.command.side_effect=AssertionError('media feature used')
                b.command=Mock(side_effect=AssertionError('task command used'));b.verify_account=Mock()
                b.send=Mock(side_effect=lambda _:b.stop.set())
                def strict_log(event, **kwargs):
                    if event == 'reply_failed':
                        raise
                with patch.object(standby,'State',return_value=state),patch.object(bridge,'model_reply',side_effect=AssertionError('chat model used')),patch.object(bridge,'log',side_effect=strict_log):
                    b.work()
                b.command.assert_not_called();b.media.command.assert_not_called();b.store.append_turn.assert_not_called()
                b.send.assert_called_once()
                self.assertIn('大肥鱼',b.send.call_args.args[0])

    @unittest.skipUnless('group_reception' in inspect.getsource(group.Room.admit),'requires deployed standby room')
    def test_group_event_is_intercepted_once_before_qzone_or_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=standby.State(Path(tmp)/'state.sqlite3');state.health(False,2)
            room=group.Room(Path(tmp)/'room');room.members_safe=Mock(return_value=True);room.send=Mock();room.generate=Mock()
            event={'post_type':'message','message_type':'group','group_id':group.GROUP,'user_id':group.OWNER,
                'self_id':group.ACCOUNTS['codex'],'message_id':1,'time':1700000000,
                'message':[{'type':'text','data':{'text':'你们给我最新一条说说点赞'}}]}
            try:
                with patch.object(standby,'State',return_value=state):
                    self.assertTrue(room.admit(event))
                    self.assertFalse(room.admit({**event,'self_id':group.ACCOUNTS['harness'],'message_id':2}))
                room.send.assert_called_once();self.assertEqual(room.send.call_args.args[0],'harness')
                self.assertIn('不开功能',room.send.call_args.args[1]);self.assertEqual(room.pending,[])
                room.generate.assert_not_called()
            finally:room.close()


if __name__=='__main__':unittest.main()
