"""Exercise the actual native controller state, without starting a connection."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


class NativeInputTests(unittest.TestCase):
    def test_fresh_session_and_back_never_send_phantom_buttons(self):
        script = textwrap.dedent('''
            import logging
            import re
            from chiaki_py import HostRegistration, Session
            from chiaki_py.lib import Settings, Target
            from chiaki_py.lib.core.log import LogLevel
            from orbit_play.inputs import InputState

            class Feedback(logging.Handler):
                def __init__(self):
                    super().__init__()
                    self.buttons = []
                def emit(self, record):
                    match = re.fullmatch(r'SendFeedbackState: ([0-9]+)', record.getMessage())
                    if match:
                        self.buttons.append(int(match[1]))

            feedback = Feedback()
            logger = logging.getLogger('chiaki_py.lib')
            logger.handlers[:] = [feedback]
            logger.setLevel(logging.DEBUG)
            logger.propagate = False
            settings = Settings()
            settings.set_log_level(LogLevel.DEBUG)
            settings.set_log_verbose(True)
            settings.set_hardware_decoder('')
            fixture = HostRegistration(host='127.0.0.1', target=Target.PS5_1,
                nickname='Offline input fixture', regist_key='0000000000000000', morning=bytes(16))
            for _ in range(3):
                # Construct only: never call connect(), start(), or enter the context.
                session = Session(fixture, settings=settings)
                feedback.buttons.clear()
                native = session.cp_session
                state = InputState(native)
                native.send_feedback_state()
                state.press('back', 'circle')
                state.release('back')
                state.press('down', 'down')
                state.release('down')
                state.press('back', 'circle')
                state.reset()
                native.release_down()
                expected = [0, 2, 0, 128, 0, 2, 0, 0]
                assert feedback.buttons == expected, (feedback.buttons, expected)
                assert not session.is_active
                del state, native, session
        ''')
        # Force nonzero allocator contents so missing native initialization is
        # reproducible instead of accidentally passing on a fresh zeroed page.
        result = subprocess.run(
            [sys.executable, '-c', script],
            cwd=Path(__file__).resolve().parent.parent,
            env={**os.environ, 'MallocScribble': '1', 'MALLOC_PERTURB_': '165',
                 'SDL_CHECK_VERSION': '0', 'SDL_DOWNLOAD_BINARIES': '0'},
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_feedback_subscriptions_touch_slots_and_muted_microphone(self):
        script = textwrap.dedent('''
            from chiaki_py import HostRegistration, Session
            from chiaki_py.lib import Settings, Target
            settings = Settings()
            settings.set_hardware_decoder('')
            fixture = HostRegistration(host='127.0.0.1', target=Target.PS5_1,
                nickname='Offline feedback fixture', regist_key='0000000000000000', morning=bytes(16))
            # Construct only: never call connect(), start(), or enter the context.
            session = Session(fixture, settings=settings)
            native = session.cp_session
            # Python keeps references to its subscriptions: they must stay valid as more are added.
            for source in (native.on_rumble(), native.on_trigger_effects(), native.on_dualsense_intensity(),
                           native.on_session_quit()):
                first = source.subscribe(lambda value: None)
                others = [source.subscribe(lambda value: None) for _ in range(20)]
                first.unsubscribe(); first.unsubscribe()
                for other in others:
                    other.unsubscribe()
            first, second = native.start_touch(100, 200), native.start_touch(5000, 5000)
            assert first >= 0 and second >= 0 and first != second, (first, second)
            assert native.start_touch(1, 1) == -1, 'only two fingers fit'
            native.set_touch(first, 300, 400)
            native.stop_touch(first)
            assert native.start_touch(1, 1) >= 0
            # Muting needs no device and never opens one.
            assert native.set_microphone_muted(True) is False and native.get_muted()
            assert not native.haptics_connected()
            del native, session
        ''')
        result = subprocess.run(
            [sys.executable, '-c', script], cwd=Path(__file__).resolve().parent.parent,
            env={**os.environ, 'MallocScribble': '1', 'MALLOC_PERTURB_': '165',
                 'SDL_CHECK_VERSION': '0', 'SDL_DOWNLOAD_BINARIES': '0'},
            capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
