import json
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from orbit_play.helper import FlowError
from orbit_play.service import Service
from orbit_play.settings import defaults
from orbit_play.storage import Store

class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.service=Service(Store(self.temp.name))
        self.service.saved['registration']={'fixture':True}
    def tearDown(self):
        self.service.close();self.temp.cleanup()
    def command(self, code):
        return [sys.executable,'-c','import sys,json,time; request=json.loads(sys.stdin.readline()); '+code]
    def test_settings_reach_worker_and_normal_close_is_not_an_error(self):
        code="assert request['settings']=="+repr(defaults())+"; print('ORBIT_PLAY_CONNECTED',flush=True)"
        with patch('orbit_play.service.engine_command',return_value=self.command(code)):
            self.service._stream()
        self.assertIsNone(self.service.player)
    def test_the_player_gets_this_copys_own_folder(self):
        # A second copy started with --state-dir must open its own control socket, not the first copy's.
        from pathlib import Path
        code="assert request['state_dir']=="+repr(str(Path(self.temp.name).resolve()))+"; print('ORBIT_PLAY_CONNECTED',flush=True)"
        with patch('orbit_play.service.engine_command',return_value=self.command(code)):
            self.service._stream()
        self.assertIsNone(self.service.player)
    def test_network_quit_is_distinct_from_shutdown_and_rejection(self):
        for reason,connected,error in [(11,True,'disconnected'),(12,True,'shutdown'),(4,False,'stream_failed')]:
            code=("print('ORBIT_PLAY_CONNECTED',flush=True); " if connected else '')+f"print('ORBIT_PLAY_QUIT:{reason}',flush=True); sys.exit(2)"
            with self.subTest(reason=reason),patch('orbit_play.service.engine_command',return_value=self.command(code)):
                with self.assertRaises(FlowError) as e:self.service._stream()
                self.assertEqual(e.exception.code,error)
                self.assertIsNone(self.service.player)
    def test_stop_terminates_hung_worker(self):
        timer=threading.Timer(.2,self.service.cancel.set)
        timer.start()
        try:
            with patch('orbit_play.service.engine_command',return_value=self.command("time.sleep(30)")):
                with self.assertRaises(FlowError) as e:self.service._stream()
            self.assertEqual(e.exception.code,'cancelled')
            self.assertIsNone(self.service.player)
        finally:timer.cancel();timer.join()
    def test_stop_terminates_registration_worker(self):
        timer=threading.Timer(.2,self.service.cancel.set);timer.start()
        try:
            with patch('orbit_play.service.engine_command',return_value=self.command('time.sleep(30)')):
                with self.assertRaises(FlowError) as e:self.service._register({})
            self.assertEqual(e.exception.code,'cancelled')
        finally:timer.cancel();timer.join()

    def test_stream_application_reason_is_numeric_and_redacted(self):
        code="print('ORBIT_PLAY_STREAM_REASON:80108b12'); print('ORBIT_PLAY_STREAM_REASON:private-token'); print('ORBIT_PLAY_QUIT:2'); sys.exit(2)"
        with patch('orbit_play.service.engine_command',return_value=self.command(code)),self.assertRaises(FlowError) as error:
            self.service._stream()
        self.assertIn('live Remote Play permission',str(error.exception))
        events=self.service.diagnostics()['events']
        self.assertTrue(any(e.get('native_code')==0x80108b12 for e in events))
        self.assertNotIn('private-token',json.dumps(events))

    def test_lost_lease_stops_hung_player(self):
        with patch('orbit_play.service.engine_command',return_value=self.command('time.sleep(30)')),patch.object(self.service,'_renew_session',side_effect=FlowError('session_expired','lease lost')),self.assertRaises(FlowError):
            self.service._stream()
        self.assertIsNone(self.service.player)

    def test_login_passcode_is_asked_once_per_run_and_reaches_the_worker(self):
        self.service.saved['identity'] = 'profile'
        code = ("print('ORBIT_PLAY_LOGIN_PIN:0',flush=True); "
                "assert sys.stdin.readline()=='LOGIN_PIN:1234\\n'; "
                "print('ORBIT_PLAY_CONNECTED',flush=True)")
        answered = threading.Event()
        def answer():
            for _ in range(100):
                if self.service.snapshot()['stage'] == 'passcode':
                    break
                time.sleep(.02)
            with self.assertRaises(FlowError):
                self.service.start('passcode', {'code': '12a4'})
            self.service.start('passcode', {'code': '1234'})
            answered.set()
        helper = threading.Thread(target=answer)
        with patch('orbit_play.service.engine_command', return_value=self.command(code)):
            helper.start()
            self.service._stream()
        helper.join(5)
        self.assertTrue(answered.is_set())
        self.assertEqual(self.service.snapshot()['stage'], 'playing')
        # A reconnect in the same run answers by itself.
        with patch('orbit_play.service.engine_command', return_value=self.command(code)):
            self.service._stream()
        self.assertEqual(self.service.passcodes, {'profile': '1234'})
        with self.assertRaises(FlowError):
            self.service.start('passcode', {'code': '1234'})

    def test_rejected_passcode_is_forgotten_and_asked_again(self):
        self.service.saved['identity'] = 'profile'
        self.service.passcodes['profile'] = '0000'
        code = ("print('ORBIT_PLAY_LOGIN_PIN:0',flush=True); "
                "assert sys.stdin.readline()=='LOGIN_PIN:0000\\n'; "
                "print('ORBIT_PLAY_LOGIN_PIN:1',flush=True); time.sleep(30)")
        with patch('orbit_play.service.engine_command', return_value=self.command(code)):
            timer = threading.Timer(1, self.service.cancel.set)
            timer.start()
            try:
                with self.assertRaises(FlowError):
                    self.service._stream()
            finally:
                timer.cancel()
        self.assertEqual(self.service.passcodes, {})
        events = self.service.diagnostics()['events']
        self.assertEqual([e['result'] for e in events if e['operation'] == 'stream_passcode'], ['requested', 'incorrect'])
        self.assertNotIn('0000', json.dumps(events))

    def test_a_slow_passcode_answer_gets_a_fresh_connection_deadline(self):
        self.service.saved['identity'] = 'profile'
        # Long enough for a slow computer to start the fake engine (Python alone takes
        # about 0.4 s on the Windows build machine); the answer still comes after it.
        self.service.connect_timeout = 1.5
        code = ("print('ORBIT_PLAY_LOGIN_PIN:0',flush=True); "
                "assert sys.stdin.readline()=='LOGIN_PIN:4321\\n'; time.sleep(.15); "
                "print('ORBIT_PLAY_CONNECTED',flush=True)")
        def answer():
            deadline = time.monotonic() + 20
            while self.service.snapshot()['stage'] != 'passcode':
                if time.monotonic() > deadline:
                    return
                time.sleep(.01)
            time.sleep(2)  # longer than the deadline
            self.service.start('passcode', {'code': '4321'})
        # A daemon, so a failure here cannot keep the test run from ending.
        helper = threading.Thread(target=answer, daemon=True)
        with patch('orbit_play.service.engine_command', return_value=self.command(code)):
            helper.start()
            self.service._stream()
        helper.join(5)
        self.assertEqual(self.service.snapshot()['stage'], 'playing')

