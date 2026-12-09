import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest
from unittest.mock import Mock

from orbit_play.inputs import InputState


class InputStateTests(unittest.TestCase):
    def setUp(self):
        self.native = Mock()
        self.state = InputState(self.native)

    def test_aliases_and_mouse_do_not_release_a_still_held_button(self):
        self.state.press('enter', 'cross')
        self.state.press('space', 'cross')
        self.state.press('mouse', 'cross')
        self.state.press('enter', 'cross')
        self.native.press_cross.assert_called_once()
        self.state.release('enter');self.state.release('mouse')
        self.native.release_cross.assert_not_called()
        self.state.release('space');self.state.release('space')
        self.native.release_cross.assert_called_once()

    def test_opposing_directions_diagonals_and_release_use_full_stick_range(self):
        self.state.press('w', 'left_up')
        self.native.set_left.assert_called_with(0,-32767)
        self.state.press('d', 'left_right')
        self.native.set_left.assert_called_with(23170,-23170)
        self.state.press('s', 'left_down')
        self.native.set_left.assert_called_with(32767,0)
        self.state.release('w')
        self.native.set_left.assert_called_with(23170,23170)
        self.state.reset()
        self.native.set_left.assert_called_with(0,0)

    def test_focus_loss_releases_buttons_triggers_and_both_sticks(self):
        for key,action in [('q','l1'),('1','l2'),('3','r2'),('a','left_left'),('l','right_right')]:
            self.state.press(key,action)
        self.state.reset()
        self.native.release_l1.assert_called_once()
        self.native.set_l2.assert_called_with(0)
        self.native.set_r2.assert_called_with(0)
        self.native.set_left.assert_called_with(0,0)
        self.native.set_right.assert_called_with(0,0)
        count=len(self.native.mock_calls);self.state.reset()
        self.assertEqual(len(self.native.mock_calls),count)

    def test_real_qt_events_are_scoped_and_released(self):
        script=textwrap.dedent('''
            from unittest.mock import Mock
            from PyQt6.QtCore import QEvent,Qt,QPointF
            from PyQt6.QtGui import QKeyEvent,QMouseEvent
            from PyQt6.QtWidgets import QApplication,QMainWindow,QWidget,QPushButton
            from orbit_play.inputs import PlayerInputs
            app=QApplication([])
            window=QMainWindow();video=QWidget();window.setCentralWidget(video)
            other=QMainWindow();native=Mock();inputs=PlayerInputs(window,video,native)
            def key(target,kind,value,repeat=False,mod=Qt.KeyboardModifier.NoModifier):
                app.sendEvent(target,QKeyEvent(kind,value,mod,'',repeat))
            down=QEvent.Type.KeyPress;up=QEvent.Type.KeyRelease
            key(video,down,Qt.Key.Key_Return)
            key(video,down,Qt.Key.Key_Return,True)
            key(video,up,Qt.Key.Key_Return,True)
            native.press_cross.assert_called_once();native.release_cross.assert_not_called()
            key(video,up,Qt.Key.Key_Return)
            native.release_cross.assert_called_once()
            key(other,down,Qt.Key.Key_Return)
            native.press_cross.assert_called_once()
            key(video,down,Qt.Key.Key_W)
            native.set_left.assert_called_with(0,-32767)
            app.sendEvent(window,QEvent(QEvent.Type.WindowDeactivate))
            native.set_left.assert_called_with(0,0)
            key(video,down,Qt.Key.Key_Q,mod=Qt.KeyboardModifier.MetaModifier)
            native.press_l1.assert_not_called()
            for kind in [QEvent.Type.MouseButtonPress,QEvent.Type.MouseButtonRelease]:
                event=QMouseEvent(kind,QPointF(3,3),QPointF(3,3),Qt.MouseButton.RightButton,Qt.MouseButton.RightButton,Qt.KeyboardModifier.NoModifier)
                app.sendEvent(video,event)
            native.press_circle.assert_called_once();native.release_circle.assert_called_once()
            button=QPushButton('Controls',window)
            app.sendEvent(button,QMouseEvent(QEvent.Type.MouseButtonPress,QPointF(1,1),QPointF(1,1),Qt.MouseButton.LeftButton,Qt.MouseButton.LeftButton,Qt.KeyboardModifier.NoModifier))
            native.press_cross.assert_called_once()
            key(video,down,Qt.Key.Key_W)
            key(video,down,Qt.Key.Key_F1)
            app.processEvents()
            native.set_left.assert_called_with(0,0)
            assert inputs.dialog.isVisible()
            calls=len(native.mock_calls)
            key(inputs.dialog.resume,down,Qt.Key.Key_Return)
            key(inputs.dialog.resume,up,Qt.Key.Key_Return)
            app.processEvents()
            assert not inputs.dialog.isVisible()
            assert len(native.mock_calls)==calls, 'Guide confirmation reached the console'
            inputs.show_controls()
            key(inputs.dialog,down,Qt.Key.Key_Escape)
            key(inputs.dialog,up,Qt.Key.Key_Escape)
            assert not inputs.dialog.isVisible()
            assert len(native.mock_calls)==calls, 'Guide dismissal reached the console'
            key(video,down,Qt.Key.Key_1)
            inputs.close();inputs.close()
            native.set_l2.assert_called_with(0)
            key(video,down,Qt.Key.Key_Return)
            native.press_cross.assert_called_once()
        ''')
        result=subprocess.run([sys.executable,'-c',script],cwd=Path(__file__).resolve().parent.parent,
                              env={**os.environ,'QT_QPA_PLATFORM':'offscreen'},capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr)


class LayoutTests(unittest.TestCase):
    def test_mouse_deflection_adds_to_the_right_stick_keys_and_clamps(self):
        native = Mock()
        state = InputState(native)
        state.press('i', 'right_up')
        native.set_right.assert_called_with(0, -32767)
        state.set_mouse(20000, 5000)
        native.set_right.assert_called_with(20000, -27767)
        state.set_mouse(40000, 0)
        native.set_right.assert_called_with(32767, -32767)
        state.reset()
        native.set_right.assert_called_with(0, 0)
        self.assertEqual(state.mouse, (0, 0))

    def test_custom_keys_commands_and_mouse_aim_in_the_player(self):
        script = textwrap.dedent('''
            from unittest.mock import Mock
            from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
            from PyQt6.QtGui import QKeyEvent, QMouseEvent
            from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget
            from orbit_play.controls import default_keymap
            from orbit_play.inputs import MouseAim, PlayerInputs
            app = QApplication([])
            window = QMainWindow(); video = QWidget(); window.setCentralWidget(video); window.resize(400, 300)
            keymap = default_keymap(); keymap['cross'] = ['K', 'MouseRight']; keymap['circle'] = []
            keymap['right_down'] = []; keymap['mic'] = ['M', 'MouseLeft']
            native = Mock(); commands = []
            inputs = PlayerInputs(window, video, native, keymap=keymap, command=commands.append)
            def key(kind, value):
                app.sendEvent(video, QKeyEvent(kind, value, Qt.KeyboardModifier.NoModifier, '', False))
            def click(kind, button):
                app.sendEvent(video, QMouseEvent(kind, QPointF(3, 3), QPointF(3, 3), button, button, Qt.KeyboardModifier.NoModifier))
            key(QEvent.Type.KeyPress, Qt.Key.Key_K); key(QEvent.Type.KeyRelease, Qt.Key.Key_K)
            native.press_cross.assert_called_once(); native.release_cross.assert_called_once()
            key(QEvent.Type.KeyPress, Qt.Key.Key_Return)
            native.press_cross.assert_called_once(); native.press_circle.assert_not_called()
            key(QEvent.Type.KeyPress, Qt.Key.Key_F); key(QEvent.Type.KeyPress, Qt.Key.Key_M)
            click(QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton)
            key(QEvent.Type.KeyPress, Qt.Key.Key_N); key(QEvent.Type.KeyPress, Qt.Key.Key_B)
            assert commands == ['stats', 'mic', 'mic', 'sound', 'picture'], commands
            click(QEvent.Type.MouseButtonPress, Qt.MouseButton.RightButton)
            assert native.press_cross.call_count == 2
            inputs.close()

            native = Mock(); warps = []
            aimed = PlayerInputs(window, video, native, mouse_aim=True, sensitivity=5)
            aimed.aim.warp = warps.append
            now = [100.0]; aimed.aim.clock = lambda: now[0]
            click(QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton)
            assert aimed.aim.captured and len(warps) == 1
            native.press_cross.assert_not_called()  # the capturing click is not a button press
            centre = aimed.aim.centre()
            def move(dx):
                app.sendEvent(video, QMouseEvent(QEvent.Type.MouseMove, QPointF(0, 0), QPointF(centre + QPoint(dx, 0)),
                                                 Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            def tick():
                now[0] += .008; aimed.aim.tick(); return native.set_right.call_args[0]
            deflection = lambda speed: round((.12 + .88 * min(1, speed / 1200)) * 32767)
            move(12)
            assert len(warps) == 2 and warps[-1] == centre
            # After a pause, 12 px counts as two ticks' worth: 750 px/s.
            assert tick() == (deflection(750), 0)
            # Events every other tick, as pointer events arrive: the stick holds steady.
            values = []
            for _ in range(12):
                move(24); values.append(tick()); values.append(tick())
            assert set(values) == {(deflection(1500), 0)}, set(values)  # past full speed (1200 px/s)
            move(-6); tick(); tick(); move(-6)
            assert tick() == (-deflection(375), 0)
            for _ in range(7): tick()
            native.set_right.assert_called_with(0, 0)  # stopping centres the stick
            key(QEvent.Type.KeyPress, Qt.Key.Key_F2)
            assert not aimed.aim.captured
            native.set_right.assert_called_with(0, 0)
            app.sendEvent(window, QEvent(QEvent.Type.WindowDeactivate))
            aimed.close()
        ''')
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parent.parent,
                                env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_key_released_with_shift_held_is_released(self):
        script = textwrap.dedent('''
            from unittest.mock import Mock
            from PyQt6.QtCore import QEvent, Qt
            from PyQt6.QtGui import QKeyEvent
            from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget
            from orbit_play.controls import default_keymap
            from orbit_play.inputs import PlayerInputs
            app = QApplication([])
            window = QMainWindow(); video = QWidget(); window.setCentralWidget(video)
            keymap = default_keymap(); keymap['l3'] = ['Shift']
            native = Mock(); inputs = PlayerInputs(window, video, native, keymap=keymap)
            none = Qt.KeyboardModifier.NoModifier; shift = Qt.KeyboardModifier.ShiftModifier
            def key(kind, value, scan, modifiers=none):
                app.sendEvent(video, QKeyEvent(kind, value, modifiers, scan, 0, 0, '', False, 1))
            key(QEvent.Type.KeyPress, Qt.Key.Key_1, 18)
            native.set_l2.assert_called_with(255)
            key(QEvent.Type.KeyPress, Qt.Key.Key_Shift, 56, shift)
            native.press_l3.assert_called_once()
            # Qt reports the 1 key as ! while Shift is down.
            key(QEvent.Type.KeyRelease, Qt.Key.Key_Exclam, 18, shift)
            native.set_l2.assert_called_with(0)
            key(QEvent.Type.KeyPress, Qt.Key.Key_Exclam, 18, shift)
            native.set_l2.assert_called_with(255)
            key(QEvent.Type.KeyRelease, Qt.Key.Key_1, 18)
            native.set_l2.assert_called_with(0)
            key(QEvent.Type.KeyRelease, Qt.Key.Key_Shift, 56)
            native.release_l3.assert_called_once()
            inputs.close()
        ''')
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parent.parent,
                                env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)


    def test_full_screen_keys_follow_each_platform_and_never_reach_the_console(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from unittest.mock import Mock
            from PyQt6.QtCore import QEvent, Qt
            from PyQt6.QtGui import QKeyEvent
            from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget
            from orbit_play import inputs as module
            from orbit_play.controls import default_keymap
            from orbit_play.player_ui import fullscreen_keys, guide_groups
            app = QApplication([])
            window = QMainWindow(); video = QWidget(); window.setCentralWidget(video)
            none, alt = Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.AltModifier
            mac = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier
            def press(value, modifiers=none):
                app.sendEvent(video, QKeyEvent(QEvent.Type.KeyPress, value, modifiers, '', False))
            for platform in ('win32', 'linux', 'darwin'):
                module.sys = SimpleNamespace(platform=platform)
                native = Mock(); commands = []
                inputs = module.PlayerInputs(window, video, native, command=commands.append)
                press(Qt.Key.Key_F11)
                press(Qt.Key.Key_Return, alt)  # Enter plays Cross, but not with Alt
                press(Qt.Key.Key_F, mac)
                # F11, then Alt+Enter on Windows and Linux or Ctrl+Cmd+F on a Mac.
                assert commands == ['fullscreen', 'fullscreen'], (platform, commands)
                native.press_cross.assert_not_called(); native.press_square.assert_not_called()
                inputs.close()
            assert fullscreen_keys(default_keymap(), 'win32') == fullscreen_keys(default_keymap(), 'linux') == 'F11'
            assert fullscreen_keys(default_keymap(), 'darwin') == '⌃⌘F'
            # F11 assigned to an action plays it; Alt+Enter is then the shortcut.
            module.sys = SimpleNamespace(platform='linux')
            keymap = default_keymap(); keymap['l3'] = ['F11']
            native = Mock(); commands = []
            inputs = module.PlayerInputs(window, video, native, keymap=keymap, command=commands.append)
            press(Qt.Key.Key_F11); press(Qt.Key.Key_Return, alt)
            native.press_l3.assert_called_once(); assert commands == ['fullscreen'], commands
            assert fullscreen_keys(keymap, 'linux') == 'Alt+Enter'
            rows = dict((action, key) for key, action in guide_groups(keymap)[1][1])
            assert rows['Full screen'] in ('Alt+Enter', '⌃⌘F'), rows
            inputs.close()
        ''')
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parent.parent,
                                env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_full_screen_hides_the_pointer_until_the_mouse_is_used(self):
        script = textwrap.dedent('''
            from types import SimpleNamespace
            from PyQt6.QtCore import QEvent, QPointF, Qt
            from PyQt6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
            from PyQt6.QtCore import QPoint
            from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget
            from orbit_play.inputs import PointerHider
            app = QApplication([])
            window = QMainWindow(); video = QWidget(); window.setCentralWidget(video); window.show()
            other = QWidget(); other.show()
            blank = lambda: video.cursor().shape() == Qt.CursorShape.BlankCursor
            none = Qt.MouseButton.NoButton; left = Qt.MouseButton.LeftButton; plain = Qt.KeyboardModifier.NoModifier
            def move(x, target=video):
                app.sendEvent(target, QMouseEvent(QEvent.Type.MouseMove, QPointF(x, 5), QPointF(x, 5), none, none, plain))
            hider = PointerHider(window, video)
            assert hider.IDLE_MS == 3000
            hider.timer.timeout.emit(); move(10)
            assert not blank() and not hider.timer.isActive()  # only in full screen
            hider.set_active(True)
            assert hider.timer.isActive()  # hides even if the mouse is never touched
            hider.timer.timeout.emit(); assert blank()
            app.sendEvent(video, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_K, plain, '', False))
            assert blank()  # keys play the game; the pointer stays hidden
            move(20); assert not blank() and hider.timer.isActive()
            hider.timer.timeout.emit(); assert blank()
            move(20); assert blank()  # the same position again is not movement
            move(30, other); assert blank()  # another window's pointer
            move(30, window.windowHandle()); assert not blank()  # reaches the window itself too
            hider.timer.timeout.emit()
            app.sendEvent(video, QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(30, 5), QPointF(30, 5), left, left, plain))
            assert not blank()
            hider.timer.timeout.emit()
            app.sendEvent(video, QWheelEvent(QPointF(30, 5), QPointF(30, 5), QPoint(), QPoint(0, 120), none, plain,
                                             Qt.ScrollPhase.NoScrollPhase, False))
            assert not blank()
            # Mouse aiming hides the pointer itself: the hider leaves the cursor to it.
            aim = SimpleNamespace(captured=True); hider.aim = aim
            video.setCursor(Qt.CursorShape.BlankCursor)
            hider.timer.timeout.emit(); move(40); assert blank() and not hider.hidden
            aim.captured = False; video.unsetCursor()
            hider.timer.timeout.emit(); assert blank()
            hider.set_active(False)
            assert not blank() and not hider.timer.isActive()
            hider.close(); hider.set_active(True); move(50)
            assert not hider.active and not hider.timer.isActive()
        ''')
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parent.parent,
                                env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
