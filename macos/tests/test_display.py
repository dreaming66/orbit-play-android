"""Exercise shutdown with the pinned native frame thread and no console/devices."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


class DisplayTests(unittest.TestCase):
    def test_closing_a_stalled_stream_disconnects_before_joining_the_frame_thread(self):
        script = textwrap.dedent('''
            import threading,time
            from types import SimpleNamespace
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QCoreApplication,QObject
            from chiaki_py.gui.stream.threads.frame_thread import FrameThread
            from orbit_play.display import Display
            app=QCoreApplication([])
            entered=threading.Event();forced=threading.Event()
            class Session:
                active=True
                cp_session=SimpleNamespace(get_video_profile=lambda:SimpleNamespace(width=2,height=2))
                frame_handler=SimpleNamespace(empty_frame=lambda *args:None)
                def frames(self,**kwargs):
                    entered.set()
                    while self.active:time.sleep(.01)
                    return
                    yield
                def disconnect(self):self.active=False
            session=Session();worker=FrameThread(session);worker.start()
            assert entered.wait(2)
            display=Display.__new__(Display);QObject.__init__(display)
            display.session=session;display.aspect_lock=None;display.frame_thread=worker
            display.controller_thread=Mock();display.audio_sink=Mock()
            def rescue():forced.set();session.disconnect()
            timer=threading.Timer(2,rescue);timer.start()
            try:
                display.close();display.close()
                assert not forced.is_set(), 'Close waited for frames before disconnecting'
                assert not worker.isRunning()
                display.controller_thread.stop.assert_called_once()
                display.audio_sink.stop.assert_called_once()
            finally:
                session.disconnect();worker.wait(2000);timer.cancel();timer.join()
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_full_screen_hides_the_bar_and_closing_lets_the_computer_sleep(self):
        script = textwrap.dedent('''
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QObject, Qt
            from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow, QWidget
            from orbit_play.display import Display
            app = QApplication([])
            window = QMainWindow(); window.video = QWidget(); window.setCentralWidget(window.video)
            window.statusBar().addWidget(QLabel('bar')); window.show(); app.processEvents()
            display = Display.__new__(Display); QObject.__init__(display)
            display.window = window; display.was_maximized = False
            from orbit_play.inputs import PointerHider
            display.pointer = PointerHider(window, window.video)
            window.installEventFilter(display)
            display.command('fullscreen'); app.processEvents()
            assert window.isFullScreen() and not window.statusBar().isVisible()
            assert display.pointer.active and display.pointer.timer.isActive()  # the pointer hides when idle
            display.pointer.timer.timeout.emit()
            display.toggle_fullscreen(); app.processEvents()
            assert not window.isFullScreen() and window.statusBar().isVisible()
            assert not display.pointer.active and window.video.cursor().shape() != Qt.CursorShape.BlankCursor
            window.showMaximized(); display.toggle_fullscreen(); display.toggle_fullscreen(); app.processEvents()
            assert window.isMaximized()  # leaving full screen restores a maximised window
            display.audio_sink = Mock(); display.player_bar = Mock(); display.sound_on = True
            display.command('sound'); display.command('sound')
            from orbit_play.display import Notice
            window.video.picture = 'fit'; display.notice = Notice(window.video)
            display.command('picture'); assert window.video.picture == 'fill' and display.notice.text() == 'PICTURE: FILL'
            display.command('picture'); display.command('picture'); assert window.video.picture == 'fit'
            assert [c.args for c in display.audio_sink.set_on.call_args_list] == [(False,), (True,)]
            assert [c.args for c in display.player_bar.set_sound.call_args_list] == [(False,), (True,)]
            display.awake = Mock(); display.session = Mock(); display.controller_thread = Mock()
            display.frame_thread = Mock(); display.audio_sink = Mock(); display.aspect_lock = None
            try:
                display.close()
            except Exception:
                pass  # the stand-in threads; the hold is released first
            display.awake.stop.assert_called_once()
            assert display.pointer.closed
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_the_mini_player_stays_on_top_in_a_corner_and_comes_back(self):
        script = textwrap.dedent('''
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QObject, QRect, Qt
            from PyQt6.QtWidgets import QApplication, QLabel, QMainWindow, QWidget
            from orbit_play.display import Display, MINI_MARGIN, MINI_MIN_WIDTH, MINI_SHARE, Notice
            app = QApplication([])
            window = QMainWindow(); window.video = QWidget(); window.setCentralWidget(window.video)
            window.statusBar().addWidget(QLabel('bar')); window.setGeometry(100, 100, 600, 340); window.show(); app.processEvents()
            display = Display.__new__(Display); QObject.__init__(display)
            display.window = window; display.was_maximized = False; display.notice = Notice(window.video)
            display.remote = Mock()
            window.installEventFilter(display)
            on_top = lambda: bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
            normal = window.geometry()
            display.command('mini'); app.processEvents()
            area = window.screen().availableGeometry()
            width = max(MINI_MIN_WIDTH, int(area.width() * MINI_SHARE))
            assert on_top() and window.isVisible() and not window.statusBar().isVisible()
            assert window.geometry() == QRect(area.right() - MINI_MARGIN - width, area.bottom() - MINI_MARGIN - width * 9 // 16,
                                              width, width * 9 // 16), window.geometry()
            assert display.notice.text() == 'MINI PLAYER'
            display.remote.refresh_window.assert_called()  # its window ID for screenshots stays right
            display.command('mini'); app.processEvents()
            assert not on_top() and window.isVisible() and window.statusBar().isVisible()
            assert window.geometry() == normal, (window.geometry(), normal)
            # From full screen: leave it first, then shrink.
            display.toggle_fullscreen(); app.processEvents(); assert window.isFullScreen()
            display.command('mini'); app.processEvents(); app.processEvents()
            assert not window.isFullScreen() and on_top() and not window.statusBar().isVisible()
            # Full screen from the mini player goes back to the window, then fills the screen.
            display.toggle_fullscreen(); app.processEvents()
            assert window.isFullScreen() and not on_top() and display.mini is None
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_the_ps5_sound_turns_off_and_on_during_the_stream(self):
        script = textwrap.dedent('''
            import threading, time
            from types import SimpleNamespace
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from chiaki_py.gui.stream import stream_display
            from orbit_play import display
            from orbit_play.settings import validate
            assert stream_display.AudioSink is display.PlayerSound
            class Output:
                def __init__(self): self.opened = False; self.history = []
                def open(self, device): self.opened = True; self.history.append('open')
                def close(self):
                    if self.opened: self.history.append('close')
                    self.opened = False
                def is_open(self): return self.opened
            frames = []
            cp = SimpleNamespace(on_audio_frame_available=lambda: SimpleNamespace(
                                     subscribe=lambda callback: (frames.append(callback), Mock())[1]),
                                 on_session_quit=lambda: SimpleNamespace(subscribe=lambda callback: Mock()))
            session = SimpleNamespace(cp_session=cp, is_active=True)
            import chiaki_py.audio_sink as module
            def sink(sound):
                display.PlayerSound.preferences = validate({'sound': sound})
                output = Output()
                module.AudioOutput = lambda cp_session: output
                return display.PlayerSound(session), output
            def wait(check):
                for _ in range(100):
                    if check(): return True
                    time.sleep(.02)
                return False
            # Off in Playback: the device stays closed when the sound arrives.
            quiet, output = sink(False)
            frames[-1](None)
            time.sleep(.3)
            assert output.history == [], output.history
            quiet.set_on(True)
            assert wait(lambda: output.history == ['open']), output.history
            quiet.set_on(False)
            assert wait(lambda: output.history == ['open', 'close']), output.history
            quiet.stop()
            # On by default; it closes when the stream ends.
            loud, output = sink(True)
            frames[-1](None)
            assert wait(lambda: output.history == ['open']), output.history
            loud.stop()
            assert output.history == ['open', 'close'], output.history
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_controller_is_read_on_the_gui_thread_released_and_found_again(self):
        script = textwrap.dedent('''
            import threading
            from types import SimpleNamespace
            from unittest.mock import Mock, call
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QCoreApplication,QTimer
            from chiaki_py.gui.stream import stream_display
            from orbit_play import display
            assert stream_display.ControllerThread is display.ControllerPoller
            app=QCoreApplication([])
            reads=[]
            import sdl3
            fake=dict(SDL_GetGamepadFromID=lambda device:'pad',SDL_GamepadConnected=lambda pad:True,
                      SDL_GetGamepadAxis=lambda pad,axis:0,SDL_GetGamepadSensorData=lambda *args:False,
                      SDL_GetGamepadTypeForID=lambda device:sdl3.SDL_GAMEPAD_TYPE_PS5,
                      SDL_GetGamepadButton=lambda pad,button:False,SDL_GetNumGamepadTouchpads=lambda pad:0,
                      SDL_GetGamepadConnectionState=lambda pad:sdl3.SDL_JOYSTICK_CONNECTION_WIRELESS,
                      SDL_GetGamepadType=lambda pad:sdl3.SDL_GAMEPAD_TYPE_PS5,
                      SDL_RumbleGamepad=Mock(),SDL_SendGamepadEffect=Mock(),SDL_UpdateGamepads=Mock())
            for name,value in fake.items():setattr(sdl3,name,value)
            class Device:
                _orig_device_info=7
                def open(self):pass
                def before_start(self):pass
                def read(self):
                    reads.append(threading.current_thread() is threading.main_thread())
                    if len(reads)==3:raise RuntimeError('unplugged')
                def close(self):reads.append('closed')
            display.SDL3Backend=SimpleNamespace(init=Mock())
            display.get_available_controllers=lambda:[SimpleNamespace(_device_info=Device())]
            subscription,left,right=Mock(),Mock(),Mock()
            display.attach_controller=lambda controller,cp:{'down_pressed':subscription,
                'left_joy_stick_changed':left,'right_joy_stick_changed':right}
            cp=Mock();poller=display.ControllerPoller(SimpleNamespace(cp_session=cp))
            poller.start()
            QTimer.singleShot(200,app.quit);app.exec()
            # The third read fails: nothing the controller pressed stays held, and the
            # poller keeps looking for a controller.
            assert reads==[True,True,True,'closed'],reads
            assert poller.timer.isActive() and poller.controller is None
            subscription.dispose.assert_called_once()
            # chiaki-py's own stick readers are replaced when the controller attaches.
            left.dispose.assert_called_once();right.dispose.assert_called_once()
            for name in display.RELEASED_BUTTONS:getattr(cp,'release_'+name).assert_called_once()
            assert cp.set_left.call_args==call(0,0) and cp.set_right.call_args==call(0,0)
            cp.set_l2.assert_called_once_with(0);cp.set_r2.assert_called_once_with(0)
            cp.send_feedback_state.assert_called_once()
            # The microphone light set meanwhile is shown on the controller found next.
            poller.show_mic(True);sdl3.SDL_SendGamepadEffect.reset_mock()
            for _ in range(display.SCAN_POLLS):poller.poll()
            assert poller.controller is not None
            assert sdl3.SDL_SendGamepadEffect.call_args[0][1].raw[8]==1
            poller.stop()
            assert not poller.timer.isActive()
            assert reads.count('closed')==2
            cp.release_down.assert_called()
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_a_disconnected_controller_is_released_and_a_dualsense_is_preferred(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QCoreApplication
            import sdl3
            from orbit_play import display
            app = QCoreApplication([])
            state = SimpleNamespace(connected=True)
            types = {1: sdl3.SDL_GAMEPAD_TYPE_XBOXONE, 2: sdl3.SDL_GAMEPAD_TYPE_PS5}
            fake = dict(SDL_GetGamepadFromID=lambda device: 'pad', SDL_GamepadConnected=lambda pad: state.connected,
                        SDL_GetGamepadAxis=lambda pad, axis: 0, SDL_GetGamepadSensorData=lambda *args: False,
                        SDL_GetGamepadTypeForID=lambda device: types[device], SDL_GetGamepadButton=lambda pad, button: False,
                        SDL_GetNumGamepadTouchpads=lambda pad: 0, SDL_GetGamepadType=lambda pad: sdl3.SDL_GAMEPAD_TYPE_PS5,
                        SDL_GetGamepadConnectionState=lambda pad: sdl3.SDL_JOYSTICK_CONNECTION_WIRED,
                        SDL_RumbleGamepad=Mock(), SDL_SendGamepadEffect=Mock(), SDL_UpdateGamepads=Mock())
            for name, value in fake.items(): setattr(sdl3, name, value)
            devices = [SimpleNamespace(_device_info=SimpleNamespace(_orig_device_info=index, open=Mock(), before_start=Mock(),
                                                                    read=Mock(), close=Mock())) for index in (1, 2)]
            display.get_available_controllers = lambda: devices
            display.attach_controller = lambda controller, cp: {}
            cp = Mock(); poller = display.ControllerPoller(SimpleNamespace(cp_session=cp))
            # A launcher's virtual Xbox controller comes first; the DualSense is read.
            assert poller.attach() and poller.controller._device_info is devices[1]._device_info
            poller.poll(); devices[1]._device_info.read.assert_called_once()
            state.connected = False  # unplugged: SDL keeps the gamepad until it is closed
            poller.poll()
            assert poller.controller is None
            devices[1]._device_info.close.assert_called_once()
            cp.release_cross.assert_called_once(); cp.disconnect_haptics.assert_called_once()
            # Without a controller, the poller only looks for one once a second.
            display.get_available_controllers = Mock(return_value=[])
            for _ in range(display.SCAN_POLLS * 2): poller.poll()
            assert display.get_available_controllers.call_count == 2
            assert sdl3.SDL_UpdateGamepads.call_count == 2
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_sticks_reach_the_console_at_full_range(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from unittest.mock import Mock, call, patch
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QCoreApplication
            import sdl3
            from orbit_play import display
            app = QCoreApplication([])
            axes = {sdl3.SDL_GAMEPAD_AXIS_LEFTX: 32767, sdl3.SDL_GAMEPAD_AXIS_LEFTY: -32768,
                    sdl3.SDL_GAMEPAD_AXIS_RIGHTX: 0, sdl3.SDL_GAMEPAD_AXIS_RIGHTY: 16384}
            fake = dict(SDL_GetGamepadFromID=Mock(return_value=object()), SDL_GamepadConnected=lambda gamepad: True,
                        SDL_GetGamepadAxis=lambda gamepad, axis: axes.get(axis, 0), SDL_GetGamepadSensorData=lambda *args: False,
                        SDL_GetGamepadButton=lambda gamepad, button: False)
            with patch.multiple(sdl3, **fake):
                cp = Mock()
                poller = display.ControllerPoller(SimpleNamespace(cp_session=cp))
                poller.read_extras = False
                poller.controller = display.PolledController.__new__(display.PolledController)
                poller.controller._device_info = SimpleNamespace(_orig_device_info=7, read=Mock(), close=Mock())
                # A full push is the console's full range, not chiaki-py's 1023.
                poller.poll()
                cp.set_left.assert_called_once_with(32767, -32768)
                cp.set_right.assert_called_once_with(0, 16384)
                poller.poll()  # unchanged sticks send nothing
                cp.set_left.assert_called_once(); cp.set_right.assert_called_once()
                axes[sdl3.SDL_GAMEPAD_AXIS_RIGHTX] = -20000
                poller.poll()
                cp.set_left.assert_called_once()
                assert cp.set_right.call_args == call(-20000, 16384), cp.set_right.call_args
                poller.subscriptions = {}
                poller.detach()
                assert cp.set_left.call_args == call(0, 0) and cp.set_right.call_args == call(0, 0)
                assert poller.sticks == [None, None]
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_motion_reaches_the_console_in_its_units(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from unittest.mock import Mock, call, patch
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QCoreApplication
            import sdl3
            from orbit_play import display
            app = QCoreApplication([])
            sensors = {sdl3.SDL_SENSOR_ACCEL: [0.0, 9.80665, 0.0], sdl3.SDL_SENSOR_GYRO: [0.5, 0.0, -0.25]}
            def read(gamepad, sensor, data, count):
                for index, value in enumerate(sensors[sensor]): data[index] = value
                return True
            fake = dict(SDL_GetGamepadFromID=Mock(return_value=object()), SDL_GamepadConnected=lambda gamepad: True,
                        SDL_GetGamepadAxis=lambda gamepad, axis: 0, SDL_GetGamepadSensorData=read,
                        SDL_GetGamepadButton=lambda gamepad, button: False)
            # Samples 4 ms apart, as a controller sends them, whatever this computer's speed.
            ticks = [0.0]
            def clock():
                ticks[0] += .004
                return ticks[0]
            with patch.multiple(sdl3, **fake), patch.object(display.time, 'monotonic', clock):
                cp = Mock()
                poller = display.ControllerPoller(SimpleNamespace(cp_session=cp))
                poller.read_extras = False
                poller.controller = display.PolledController.__new__(display.PolledController)
                poller.controller._device_info = SimpleNamespace(_orig_device_info=7, read=Mock(), close=Mock())
                poller.poll()
                # SDL's m/s² become g; rad/s stay as they are.
                accel = cp.set_accelerometer.call_args[0]
                assert [round(value, 6) for value in accel] == [0, 1, 0], accel
                assert cp.set_gyroscope.call_args == call(0.5, 0.0, -0.25), cp.set_gyroscope.call_args
                orientation = cp.set_orientation.call_args[0]  # the first sample: at rest
                assert [round(value, 9) for value in orientation] == [0, 0, 0, 1], orientation
                poller.poll()  # the same sample sends nothing
                cp.set_gyroscope.assert_called_once()
                sensors[sdl3.SDL_SENSOR_GYRO] = [0.0, 2.0, 0.0]
                poller.poll()
                assert cp.set_gyroscope.call_args == call(0.0, 2.0, 0.0)
                x, y, z, w = cp.set_orientation.call_args[0]
                # A unit quaternion, give or take chiaki-ng's smoothing of each part
                # (within about 0.1% at a controller's sample rate).
                assert abs(x * x + y * y + z * z + w * w - 1) < 1e-4
                poller.subscriptions = {}
                poller.detach()  # a controller at rest
                assert cp.set_accelerometer.call_args == call(0, 1, 0)
                assert cp.set_gyroscope.call_args == call(0, 0, 0)
                assert cp.set_orientation.call_args == call(0.0, 0.0, 0.0, 1.0)
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_controller_buttons_follow_the_layout(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from unittest.mock import Mock, call, patch
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QCoreApplication
            import sdl3
            from orbit_play import display
            from orbit_play.controls import PAD_BUTTONS
            from orbit_play.settings import validate
            app = QCoreApplication([])
            down, axes = set(), {}
            fake = dict(SDL_GetGamepadFromID=Mock(return_value=object()), SDL_GamepadConnected=lambda gamepad: True,
                        SDL_GetGamepadAxis=lambda gamepad, axis: axes.get(axis, 0), SDL_GetGamepadSensorData=lambda *args: False,
                        SDL_GetGamepadButton=lambda gamepad, button: button in down)
            def poller_with(**layout):
                display.ControllerPoller.preferences = validate({'pad': layout})
                poller = display.ControllerPoller(SimpleNamespace(cp_session=Mock()))
                poller.read_extras = False
                poller.controller = display.PolledController.__new__(display.PolledController)
                poller.controller._device_info = SimpleNamespace(_orig_device_info=7, read=Mock(), close=Mock())
                return poller, poller.session.cp_session
            with patch.multiple(sdl3, **fake):
                # Every button of the layout is one SDL knows, and unchanged it sends its usual input.
                buttons, triggers = display.pad_sources(sdl3)
                assert set(buttons) | set(triggers) == {name for name, _, _ in PAD_BUTTONS}
                poller, cp = poller_with()
                for name, _, action in PAD_BUTTONS:
                    if name in triggers or action in ('', 'mic'): continue
                    down.add(buttons[name]); poller.poll()
                    getattr(cp, 'press_' + action).assert_called_once_with()
                    down.clear(); poller.poll()
                    getattr(cp, 'release_' + action).assert_called_once_with()
                # A trigger sends how far it is pulled, once for each change.
                axes[sdl3.SDL_GAMEPAD_AXIS_LEFT_TRIGGER] = 16384; poller.poll(); poller.poll()
                cp.set_l2.assert_called_once_with(127)
                axes[sdl3.SDL_GAMEPAD_AXIS_LEFT_TRIGGER] = 32767; poller.poll()
                assert cp.set_l2.call_args == call(255)
                axes.clear(); poller.poll()
                assert cp.set_l2.call_args == call(0)
                cp.set_r2.assert_not_called()
                # A back paddle sends nothing until it is given an input.
                down.add(sdl3.SDL_GAMEPAD_BUTTON_RIGHT_PADDLE1); poller.poll(); down.clear(); poller.poll()
                assert cp.press_cross.call_count == 1

                # Changed: face buttons swapped, a paddle as L2, the left trigger as L1, Share as the
                # touchpad click, the left stick click as nothing.
                poller, cp = poller_with(south='circle', east='cross', right_paddle1='l2', left_trigger='l1',
                                         misc1='touchpad', left_stick='', north='cross')
                down.add(sdl3.SDL_GAMEPAD_BUTTON_SOUTH); poller.poll()
                cp.press_circle.assert_called_once_with(); cp.press_cross.assert_not_called()
                # Two buttons on one input hold it together: released when the last one is.
                down.add(sdl3.SDL_GAMEPAD_BUTTON_EAST); poller.poll()
                down.add(sdl3.SDL_GAMEPAD_BUTTON_NORTH); poller.poll()
                cp.press_cross.assert_called_once_with()
                down.discard(sdl3.SDL_GAMEPAD_BUTTON_EAST); poller.poll()
                cp.release_cross.assert_not_called()
                down.discard(sdl3.SDL_GAMEPAD_BUTTON_NORTH); poller.poll()
                cp.release_cross.assert_called_once_with()
                down.clear(); poller.poll()
                down.add(sdl3.SDL_GAMEPAD_BUTTON_RIGHT_PADDLE1); poller.poll()
                cp.set_l2.assert_called_once_with(255)
                down.clear(); poller.poll()
                assert cp.set_l2.call_args == call(0)
                # A trigger that sends a button presses it once pulled far enough.
                axes[sdl3.SDL_GAMEPAD_AXIS_LEFT_TRIGGER] = 5000; poller.poll()
                cp.press_l1.assert_not_called()
                axes[sdl3.SDL_GAMEPAD_AXIS_LEFT_TRIGGER] = 20000; poller.poll(); poller.poll()
                cp.press_l1.assert_called_once_with()
                axes.clear(); poller.poll()
                cp.release_l1.assert_called_once_with()
                assert cp.set_l2.call_count == 2
                pressed = Mock(); poller.mic_pressed = pressed
                down.update({sdl3.SDL_GAMEPAD_BUTTON_MISC1, sdl3.SDL_GAMEPAD_BUTTON_LEFT_STICK}); poller.poll()
                cp.press_touchpad.assert_called_once_with(); pressed.assert_not_called(); cp.press_l3.assert_not_called()
                # Unplugged while held: everything is let go, and the next controller starts clean.
                poller.detach()
                assert poller.pad_held == set() and poller.pad_triggers == {'l2': 0, 'r2': 0}
                cp.release_touchpad.assert_called()
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_stream_stats_show_the_measured_packet_loss(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtWidgets import QApplication
            from orbit_play import display
            app = QApplication([])
            cp = SimpleNamespace(get_average_packet_loss=lambda: 0.0137)
            assert display.describe_loss(cp) == '1.4% packet loss'
            assert display.describe_loss(SimpleNamespace(get_average_packet_loss=lambda: -0.1)) == '0.0% packet loss'
            assert display.describe_loss(SimpleNamespace()) == ''  # an engine without it shows nothing
            stats = display.StreamStats.__new__(display.StreamStats)
            texts = []
            stats.describe = lambda: 'H.264 · hardware decoding'
            stats.loss = lambda: display.describe_loss(cp)
            stats.set_text = texts.append
            stats._on_fps(59.6, 4.04, 6.0)
            assert texts[-1] == 'STREAM / 60 FPS\\n4.0 ms render · 6.0 ms total\\n1.4% packet loss\\nH.264 · hardware decoding', texts
            stats.loss = lambda: ''
            stats._on_fps(30, 1, 2)
            assert texts[-1] == 'STREAM / 30 FPS\\n1.0 ms render · 2.0 ms total\\nH.264 · hardware decoding', texts
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_the_picture_fits_fills_or_stretches_to_the_window(self):
        script = textwrap.dedent('''
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QRect, QSize
            from orbit_play.display import picture_rect
            frame = QSize(1280, 720)
            # A 16:10 screen: fit leaves bars above and below, fill crops the sides.
            assert picture_rect(frame, 1440, 900, 'fit') == QRect(0, 45, 1440, 810)
            assert picture_rect(frame, 1440, 900, 'fill') == QRect(-80, 0, 1600, 900)
            assert picture_rect(frame, 1440, 900, 'stretch') == QRect(0, 0, 1440, 900)
            # A window of the picture's own shape is the same in every mode.
            assert {picture_rect(frame, 1920, 1080, mode) for mode in ('fit', 'fill', 'stretch')} == {QRect(0, 0, 1920, 1080)}
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_feedback_touchpad_and_mute_button_follow_the_preferences(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from unittest.mock import Mock, patch
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QCoreApplication
            import sdl3
            from orbit_play import display
            from orbit_play.settings import validate
            app = QCoreApplication([])
            report = display.dualsense_effect(0x32, list(range(1, 23)))
            assert len(report) == 47 and report[0] == 0x0c and report[1] == 0x40 and report[36] == 0x32
            assert list(report[21:32]) == list(range(1, 12)) and list(report[10:21]) == list(range(12, 23))
            muted = display.dualsense_effect(mic_muted=True)
            # Only the mute light: byte 9 would power down or mute the controller's own audio.
            assert (muted[0], muted[1], muted[8], muted[9]) == (0, 0x01, 1, 0), list(muted)
            fingers = {0: (True, .5, .25)}
            def finger(gamepad, pad, index, down, x, y, pressure):
                state = fingers.get(index, (False, 0, 0))
                down._obj.value, x._obj.value, y._obj.value = state
                return True
            calls = SimpleNamespace(button=False)
            fake = dict(SDL_RumbleGamepad=Mock(return_value=True), SDL_SendGamepadEffect=Mock(return_value=True),
                        SDL_GetGamepadFromID=Mock(return_value=object()), SDL_GetGamepadType=Mock(return_value=sdl3.SDL_GAMEPAD_TYPE_PS5),
                        SDL_GetGamepadConnectionState=Mock(return_value=sdl3.SDL_JOYSTICK_CONNECTION_WIRELESS),
                        SDL_GetNumGamepadTouchpads=Mock(return_value=1), SDL_GetGamepadTouchpadFinger=finger,
                        SDL_GetGamepadButton=lambda gamepad, button: calls.button and button == sdl3.SDL_GAMEPAD_BUTTON_MISC1,
                        SDL_GetGamepadAxis=lambda gamepad, axis: 0)
            with patch.multiple(sdl3, **fake):
                cp = Mock(); cp.start_touch.return_value = 0
                display.ControllerPoller.preferences = validate({'rumble': 'weak', 'triggers': False})
                poller = display.ControllerPoller(SimpleNamespace(cp_session=cp))
                poller.controller = display.PolledController.__new__(display.PolledController)
                poller.controller._device_info = SimpleNamespace(_orig_device_info=7, read=Mock(), close=Mock())
                poller.connect_feedback()
                cp.connect_haptics.assert_not_called()  # Bluetooth: haptics arrive as rumble
                poller.rumble([40000, 10000, 1])
                sdl3.SDL_RumbleGamepad.assert_called_with(sdl3.SDL_GetGamepadFromID.return_value, 20000, 5000, 250)
                poller.rumble([65535, 0, 0])  # the console's rumble lasts until it changes
                sdl3.SDL_RumbleGamepad.assert_called_with(sdl3.SDL_GetGamepadFromID.return_value, 32768, 0, 5000)
                poller.set_intensity([0x93]); assert poller.intensity == 0x93
                poller.trigger_effects(list(range(22)))
                sdl3.SDL_SendGamepadEffect.assert_not_called()
                poller.read_touchpad()
                cp.start_touch.assert_called_once_with(960, 270)
                fingers[0] = (True, .5, .5); poller.read_touchpad()
                cp.set_touch.assert_called_once_with(0, 960, 540)
                poller.read_touchpad(); cp.set_touch.assert_called_once()
                # The mute button switches the microphone once for each press.
                pressed = Mock(); poller.mic_pressed = pressed
                calls.button = True; poller.read_buttons(); poller.read_buttons()
                pressed.assert_called_once()
                calls.button = False; poller.read_buttons(); calls.button = True; poller.read_buttons()
                assert pressed.call_count == 2
                cp.press_cross.assert_not_called()
                poller.subscriptions = {}
                controller = poller.controller
                poller.detach()
                cp.stop_touch.assert_called_once_with(0)
                sdl3.SDL_RumbleGamepad.assert_called_with(sdl3.SDL_GetGamepadFromID.return_value, 0, 0, 0)
                off = sdl3.SDL_SendGamepadEffect.call_args[0][1].raw
                assert off[21] == 0x05 and off[10] == 0x05, list(off)
                cp.disconnect_haptics.assert_called_once()
                for subscription in (cp.on_rumble.return_value, cp.on_trigger_effects.return_value, cp.on_dualsense_intensity.return_value):
                    subscription.subscribe.return_value.unsubscribe.assert_called_once()
                display.ControllerPoller.preferences = validate({})
                wired = display.ControllerPoller(SimpleNamespace(cp_session=cp))
                wired.controller = controller
                sdl3.SDL_GetGamepadConnectionState.return_value = sdl3.SDL_JOYSTICK_CONNECTION_WIRED
                wired.connect_feedback()
                cp.connect_haptics.assert_called_once()
                wired.trigger_effects([1] * 22)
                sdl3.SDL_SendGamepadEffect.assert_called()
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)
