import contextlib
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from unittest.mock import patch

from orbit_play.remote_control import CommandError, parse
from orbit_play.settings import validate


# On Mac and Linux player control listens on a Unix socket; on Windows on a port of this
# computer only (PortTests below, which run everywhere).
unix_only = unittest.skipIf(sys.platform == 'win32', 'Unix sockets are the Mac and Linux channel')


def run(script):
    return subprocess.run([sys.executable, '-c', textwrap.dedent(script)], cwd=Path(__file__).resolve().parent.parent,
                          env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=30)


class ParseTests(unittest.TestCase):
    def test_commands_and_their_defaults(self):
        self.assertEqual(parse(['press', 'cross']), ('press', 'cross', 100))
        self.assertEqual(parse(['press', 'circle', '250']), ('press', 'circle', 250))
        self.assertEqual(parse(['hold', 'down']), ('hold', 'down', None))
        self.assertEqual(parse(['hold', 'r2', '40']), ('hold', 'r2', 40))
        self.assertEqual(parse(['release', 'all']), ('release', 'all'))
        self.assertEqual(parse(['release', 'l1']), ('release', 'l1'))
        self.assertEqual(parse(['stick', 'left', '0', '-1', '500']), ('stick', 'left', 0.0, -1.0, 500))
        self.assertEqual(parse(['stick', 'right', '0.5', '0.25']), ('stick', 'right', 0.5, 0.25, None))
        self.assertEqual(parse(['status']), ('status',))

    def test_refusals_name_what_was_wrong(self):
        for words, code in ((['jump'], 'unknown_command'), ([], 'unknown_command'), (['press'], 'bad_arguments'),
                            (['tap', 'cross'], 'unknown_command'),
                            (['press', 'mic'], 'unknown_button'), (['press', 'cross', '0'], 'bad_duration'),
                            (['press', 'cross', '10001'], 'bad_duration'), (['hold', 'cross', '1.5'], 'bad_duration'),
                            (['stick', 'up', '0', '0'], 'bad_stick'), (['stick', 'left', '2', '0'], 'bad_stick'),
                            (['stick', 'left', 'nan', '0'], 'bad_stick'), (['stick', 'left', '0'], 'bad_arguments'),
                            (['status', 'now'], 'bad_arguments'), (['release', 'all', 'now'], 'bad_arguments')):
            with self.subTest(words=words), self.assertRaises(CommandError) as refused:
                parse(words)
            self.assertEqual(str(refused.exception), code)

    def test_setting_is_off_unless_turned_on(self):
        self.assertIs(validate({})['remote_control'], False)
        self.assertIs(validate({'remote_control': True})['remote_control'], True)
        with self.assertRaises(Exception):
            validate({'remote_control': 'yes'})


@unix_only
class SocketTests(unittest.TestCase):
    def test_commands_reach_the_session_through_the_private_socket(self):
        result = run('''
            import stat, tempfile, threading, time
            from pathlib import Path
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication
            from orbit_play.remote_control import RemoteControl, SOCKET_NAME, TOKEN_NAME

            from orbit_play import control

            folder = Path(tempfile.mkdtemp())
            app = QApplication([])
            native = Mock()
            remote = RemoteControl(native, folder)
            print('before start', control.send(['status'], folder))
            remote.start()
            print('socket mode', oct(stat.S_IMODE((folder / SOCKET_NAME).stat().st_mode)))
            print('token mode', oct(stat.S_IMODE((folder / TOKEN_NAME).stat().st_mode)))
            results = []

            def client():
                started = time.monotonic()
                results.append(('timed press', control.send(['press', 'cross', '150'], folder), time.monotonic() - started >= 0.14))
                results.append(('cli press', control.main(['press', 'square'], folder)))
                results.append(('hold', control.send(['hold', 'down'], folder)))
                results.append(('trigger', control.send(['hold', 'l2'], folder)))
                results.append(('stick', control.send(['stick', 'left', '0', '-1'], folder)))
                results.append(('status', control.send(['status'], folder)))
                results.append(('release', control.send(['release', 'all'], folder)))
                results.append(('unknown', control.send(['jump'], folder)))
                import socket
                raw = socket.socket(socket.AF_UNIX); raw.connect(str(folder / SOCKET_NAME))
                raw.sendall(b'0000 press cross\\n'); results.append(('wrong token', raw.recv(200).decode().strip())); raw.close()
                QTimer.singleShot(0, app.quit)
            threading.Thread(target=client, daemon=True).start()
            QTimer.singleShot(10000, app.quit)
            app.exec()
            for entry in results:
                print(*entry)
            print('calls', [call[0] for call in native.method_calls])
            print('trigger values', [call.args for call in native.method_calls if call[0] == 'set_l2'])
            print('stick values', [call.args for call in native.method_calls if call[0] == 'set_left'])
            remote.close()
            print('after close', sorted(path.name for path in folder.iterdir()), control.send(['status'], folder))
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout
        self.assertIn("before start (2, {'ok': False, 'error': 'not_running', 'hint':", out)
        self.assertIn('socket mode 0o600', out)
        self.assertIn('token mode 0o600', out)
        self.assertIn("timed press (0, {'ok': True}) True", out)
        self.assertIn("hold (0, {'ok': True})", out)
        self.assertIn("status (0, {'ok': True, 'held': ['down', 'l2'], 'left': [0.0, -1.0], 'right': [0.0, 0.0]})", out)
        self.assertIn("unknown (1, {'ok': False, 'error': 'unknown_command'})", out)
        self.assertIn('wrong token {"ok": false, "error": "unauthorized"}', out)
        self.assertIn("calls ['press_cross', 'release_cross', 'press_square', 'release_square', 'press_down', 'set_l2', 'set_left', 'release_down', 'set_l2', 'set_left']", out)
        self.assertIn('trigger values [(255,), (0,)]', out)
        self.assertIn('stick values [(0, -32767), (0, 0)]', out)
        self.assertIn("after close [] (2, {'ok': False, 'error': 'not_running', 'hint':", out)

    def test_a_second_player_leaves_the_first_ones_socket_alone(self):
        result = run('''
            import tempfile
            from pathlib import Path
            from unittest.mock import Mock
            from PyQt6.QtWidgets import QApplication
            from orbit_play.remote_control import RemoteControl, SOCKET_NAME

            folder = Path(tempfile.mkdtemp()); app = QApplication([])
            (folder / SOCKET_NAME).write_text('left behind by a crash')
            first = RemoteControl(Mock(), folder); first.start()
            second = RemoteControl(Mock(), folder)
            try:
                second.start()
            except OSError as refused:
                print('second refused:', refused)
            print('first token kept', (folder / 'player-input.token').read_text().strip() == first.server.token)
            first.close()
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('second refused: Another player is already listening.', result.stdout)
        self.assertIn('first token kept True', result.stdout)

    def test_two_copies_each_have_their_own_controls(self):
        result = run('''
            import os, tempfile, threading
            from pathlib import Path
            from unittest.mock import Mock
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication
            from orbit_play.remote_control import RemoteControl

            from orbit_play import control
            app = QApplication([])
            first_dir, second_dir = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
            first, second = Mock(), Mock()
            copies = [RemoteControl(first, first_dir), RemoteControl(second, second_dir)]
            for copy in copies:
                copy.start()
            results = []

            def client():
                results.append(control.main(['--state-dir', str(first_dir), 'press', 'cross']))
                results.append(control.main(['--state-dir=' + str(second_dir), 'press', 'circle']))
                os.environ['ORBIT_PLAY_STATE_DIR'] = str(second_dir)
                results.append(control.main(['press', 'square']))
                results.append(control.main(['--state-dir']))
                QTimer.singleShot(0, app.quit)
            threading.Thread(target=client, daemon=True).start()
            QTimer.singleShot(10000, app.quit)
            app.exec()
            for copy in copies:
                copy.close()
            print('exit statuses', results)
            print('first', [call[0] for call in first.method_calls])
            print('second', [call[0] for call in second.method_calls])
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('exit statuses [0, 0, 0, 1]', result.stdout)
        self.assertIn("first ['press_cross', 'release_cross']", result.stdout)
        self.assertIn("second ['press_circle', 'release_circle', 'press_square', 'release_square']", result.stdout)

    def test_stop_from_orbit_play_removes_the_control_files(self):
        # Orbit Play stops a player with SIGTERM; the player must still close its controls.
        import signal, tempfile, time
        folder = Path(tempfile.mkdtemp())
        player = subprocess.Popen([sys.executable, '-c', textwrap.dedent(f'''
            from pathlib import Path
            from unittest.mock import Mock
            from PyQt6.QtWidgets import QApplication
            from orbit_play.display import quit_on_terminate
            from orbit_play.remote_control import RemoteControl
            app = QApplication([])
            remote = RemoteControl(Mock(), Path({str(folder)!r})); remote.start()
            quit_on_terminate(app)
            try:
                app.exec()
            finally:
                remote.close()
                print('closed', flush=True)
        ''')], cwd=Path(__file__).resolve().parent.parent, env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            for _ in range(100):
                if (folder / 'player-input.sock').exists():
                    break
                time.sleep(0.05)
            self.assertTrue((folder / 'player-input.sock').exists())
            player.send_signal(signal.SIGTERM)
            out, err = player.communicate(timeout=5)
        finally:
            if player.poll() is None:
                player.kill()
        self.assertEqual(player.returncode, 0, err)
        self.assertIn('closed', out)
        self.assertEqual(sorted(path.name for path in folder.iterdir()), [])

    def test_status_names_the_stream_window_for_screenshots(self):
        result = run('''
            import os, tempfile, threading
            from pathlib import Path
            from unittest.mock import Mock
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication, QMainWindow
            from orbit_play.remote_control import RemoteControl

            from orbit_play import control
            app = QApplication([])
            window = QMainWindow(); window.setWindowTitle('Orbit Play Player · ps5-2'); window.show()
            folder = Path(tempfile.mkdtemp())
            remote = RemoteControl(Mock(), folder, window); remote.start()
            answer = []
            def client():
                answer.append(control.send(['status'], folder)[1]); QTimer.singleShot(0, app.quit)
            QTimer.singleShot(200, lambda: threading.Thread(target=client, daemon=True).start())
            QTimer.singleShot(10000, app.quit)
            app.exec(); remote.close()
            print('pid matches', answer[0]['pid'] == os.getpid())
            print('title', answer[0]['title'])
            print('window', answer[0]['window'])  # no window system ID on the offscreen platform
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('pid matches True', result.stdout)
        self.assertIn('title Orbit Play Player · ps5-2', result.stdout)
        self.assertIn('window None', result.stdout)


@unix_only
class ChoosePs5Tests(unittest.TestCase):
    def test_the_tool_refuses_without_a_chosen_ps5(self):
        import contextlib, io
        from unittest.mock import patch
        from orbit_play import control
        output = io.StringIO()
        environ = {key: value for key, value in os.environ.items() if key != 'ORBIT_PLAY_STATE_DIR'}
        with patch.dict(os.environ, environ, clear=True), patch.object(control, 'send') as send, \
                contextlib.redirect_stdout(output):
            status = control.main(['press', 'cross'])
        self.assertEqual(status, 1)
        send.assert_not_called()  # nothing reaches any PS5
        self.assertIn('"error": "no_ps5_chosen"', output.getvalue())


class AppCommandTests(unittest.TestCase):
    def test_the_app_runs_control_without_loading_the_player(self):
        # The built app is the command (OrbitPlay control ...), so no Python install is needed.
        result = run('''
            import atexit, runpy, sys
            atexit.register(lambda: print('qt loaded', 'PyQt6' in sys.modules))
            sys.argv = ['OrbitPlay', 'control', '--state-dir', '/nonexistent-orbit-play', 'status']
            runpy.run_path('tools/entry.py', run_name='__main__')
        ''')
        self.assertEqual(result.returncode, 2, result.stderr)
        # The same answer on every system: Windows has its own channel since 0.8.0.
        self.assertIn('"error": "not_running"', result.stdout)
        self.assertIn('qt loaded False', result.stdout)
        usage = run('''
            import runpy, sys
            sys.argv = ['/Applications/Orbit Play.app/Contents/MacOS/OrbitPlay', 'control']
            sys.executable = sys.argv[0]
            runpy.run_path('tools/entry.py', run_name='__main__')
        ''')
        self.assertEqual(usage.returncode, 1, usage.stderr)
        self.assertIn('  OrbitPlay control press cross', usage.stdout)
        self.assertNotIn('{prog}', usage.stdout)

    def test_without_unix_sockets_or_a_saved_port_no_player_is_listening(self):
        from orbit_play import control
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, patch.object(control, 'socket', types.SimpleNamespace()), \
                contextlib.redirect_stdout(output):
            (Path(folder) / 'player-input.token').write_text('left behind\n')
            status = control.main(['--state-dir', folder, 'press', 'cross'])
        self.assertEqual(status, 2)
        self.assertIn('"error": "not_running"', output.getvalue())


class PortTests(unittest.TestCase):
    """The channel Windows uses: a port of this computer only, saved beside the token. It works
    on every system, so it is tested on every system."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name)
        self.delivered = []

    def tearDown(self):
        self.temp.cleanup()

    def server(self):
        from orbit_play.remote_control import ControlServer
        def deliver(command, done):
            self.delivered.append(command)
            done.set()
            return True
        server = ControlServer(self.folder, deliver, lambda: {'held': []}, tcp=True)
        self.addCleanup(server.stop)
        return server

    def test_commands_reach_the_player_through_the_saved_port(self):
        from orbit_play import control
        self.assertEqual(control.send(['status'], self.folder)[1]['error'], 'not_running')
        server = self.server()
        server.start()
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ['player-input.port', 'player-input.token'])
        if os.name == 'posix':
            for name in ('player-input.port', 'player-input.token'):
                self.assertEqual(stat.S_IMODE((self.folder / name).stat().st_mode), 0o600)
        # Only this computer can reach it.
        self.assertEqual(server.listener.getsockname(), ('127.0.0.1', int((self.folder / 'player-input.port').read_text())))
        self.assertEqual(control.send(['status'], self.folder), (0, {'ok': True, 'held': []}))
        self.assertEqual(control.send(['press', 'cross'], self.folder), (0, {'ok': True}))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(control.main(['--state-dir', str(self.folder), 'hold', 'down']), 0)
        self.assertEqual(json.loads(output.getvalue()), {'ok': True})
        self.assertEqual(self.delivered, [('press', 'cross', 100), ('hold', 'down', None)])
        self.assertEqual(control.send(['jump'], self.folder), (1, {'ok': False, 'error': 'unknown_command'}))
        server.stop()
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(control.send(['status'], self.folder)[1]['error'], 'not_running')

    def test_a_connection_without_the_token_is_closed_at_its_first_line(self):
        server = self.server()
        server.start()
        with socket.create_connection(server.listener.getsockname(), timeout=5) as raw:
            raw.sendall(b'0000 press cross\n')
            self.assertEqual(json.loads(raw.recv(200)), {'ok': False, 'error': 'unauthorized'})
            self.assertEqual(raw.recv(200), b'')
        self.assertEqual(self.delivered, [])
        # With it, one connection carries several commands, as on the Unix socket.
        with socket.create_connection(server.listener.getsockname(), timeout=5) as raw:
            for _ in range(2):
                raw.sendall((server.token + ' press cross\n').encode())
                self.assertEqual(json.loads(raw.recv(200)), {'ok': True})
        self.assertEqual(len(self.delivered), 2)

    def test_a_second_player_leaves_the_first_ones_port_alone_and_a_dead_one_is_replaced(self):
        first, second = self.server(), self.server()
        first.start()
        with self.assertRaises(OSError) as refused:
            second.start()
        self.assertEqual(str(refused.exception), 'Another player is already listening.')
        self.assertEqual((self.folder / 'player-input.token').read_text().strip(), first.token)
        port = first.listener.getsockname()[1]
        first.stop()
        # Left behind by a player that crashed: nobody answers on that port any more.
        (self.folder / 'player-input.port').write_text(f'{port}\n')
        (self.folder / 'player-input.token').write_text('left behind\n')
        second.start()
        self.assertEqual((self.folder / 'player-input.token').read_text().strip(), second.token)
        self.assertEqual(int((self.folder / 'player-input.port').read_text()), second.listener.getsockname()[1])
        # Stopping the first one again never removes the second one's files.
        first.stop()
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_a_saved_port_that_is_not_a_port_is_not_followed(self):
        from orbit_play import control
        (self.folder / 'player-input.token').write_text('token\n')
        for text in ('', 'abc', '0', '70000', '80 80', '-1'):
            (self.folder / 'player-input.port').write_text(text)
            self.assertEqual(control.send(['status'], self.folder)[1]['error'], 'not_running', text)


class CopyNameTests(unittest.TestCase):
    def test_only_other_folders_are_named(self):
        from orbit_play.storage import copy_name, default_path
        self.assertEqual(copy_name(None), '')
        self.assertEqual(copy_name(str(default_path())), '')
        self.assertEqual(copy_name('~/OrbitPlay/ps5-2'), 'ps5-2')


if __name__ == '__main__':
    unittest.main()
