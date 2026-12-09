"""Keyboard/mouse controller emulation, scoped to the focused player window."""
import ctypes
import ctypes.util
import functools
import math
import sys
import time

from PyQt6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QApplication, QWidget

from .controls import default_keymap
from .player_ui import ControlsGuide

BUTTONS = {'cross', 'circle', 'square', 'triangle', 'up', 'down', 'left', 'right',
           'l1', 'r1', 'l3', 'r3', 'options', 'create', 'ps', 'touchpad'}
# Player actions that are not PS5 inputs. Full screen has fixed keys (fullscreen_key).
COMMANDS = {'mic', 'sound', 'picture', 'mini', 'stats'}
_NAMED_KEYS = {
    'Up': ('Key_Up',), 'Down': ('Key_Down',), 'Left': ('Key_Left',), 'Right': ('Key_Right',),
    'Enter': ('Key_Return', 'Key_Enter'), 'Space': ('Key_Space',), 'Escape': ('Key_Escape',),
    'Backspace': ('Key_Backspace',), 'Tab': ('Key_Tab', 'Key_Backtab'), 'Shift': ('Key_Shift',),
    'Comma': ('Key_Comma',), 'Period': ('Key_Period',), 'Slash': ('Key_Slash',),
    'Semicolon': ('Key_Semicolon',), 'Quote': ('Key_Apostrophe',), 'BracketLeft': ('Key_BracketLeft',),
    'BracketRight': ('Key_BracketRight',), 'Minus': ('Key_Minus',), 'Equal': ('Key_Equal',),
    'Backslash': ('Key_Backslash',), 'Backquote': ('Key_QuoteLeft',), 'Insert': ('Key_Insert',),
    'Delete': ('Key_Delete',), 'Home': ('Key_Home',), 'End': ('Key_End',),
    'PageUp': ('Key_PageUp',), 'PageDown': ('Key_PageDown',),
}


def qt_keys(name):
    """The Qt keys a key name from controls.py stands for."""
    if name in _NAMED_KEYS:
        names = _NAMED_KEYS[name]
    else:
        names = ('Key_' + name,)  # letters, digits and F3–F12
    return [getattr(Qt.Key, key) for key in names]


MOUSE_NAMES = {'MouseLeft': Qt.MouseButton.LeftButton, 'MouseRight': Qt.MouseButton.RightButton,
               'MouseMiddle': Qt.MouseButton.MiddleButton}


def bindings(keymap):
    """Split a layout into {Qt key: action} and {mouse button: action}."""
    keys, mouse = {}, {}
    for action, names in keymap.items():
        for name in names:
            if name in MOUSE_NAMES:
                mouse[MOUSE_NAMES[name]] = action
            else:
                for key in qt_keys(name):
                    keys[key] = action
    return keys, mouse


KEYS, MOUSE = bindings(default_keymap())
STICK_MAX = 32767


def clamp_stick(value):
    return max(-STICK_MAX, min(STICK_MAX, round(value)))


class InputState:
    """Track physical sources so aliases and opposing directions release correctly."""

    def __init__(self, session):
        self.session = session
        self.held = {}
        self.mouse = (0, 0)

    @staticmethod
    def stick(actions, name):
        x = int(name + '_right' in actions) - int(name + '_left' in actions)
        y = int(name + '_down' in actions) - int(name + '_up' in actions)
        scale = STICK_MAX / math.sqrt(2) if x and y else STICK_MAX
        return round(x * scale), round(y * scale)

    def right_stick(self, actions, mouse):
        x, y = self.stick(actions, 'right')
        return clamp_stick(x + mouse[0]), clamp_stick(y + mouse[1])

    def _apply(self, before, mouse_before=None):
        mouse_before = self.mouse if mouse_before is None else mouse_before
        after = set(self.held.values())
        for action in (before - after) & BUTTONS:
            getattr(self.session, 'release_' + action)()
        for action in (after - before) & BUTTONS:
            getattr(self.session, 'press_' + action)()
        for trigger in ('l2', 'r2'):
            if (trigger in before) != (trigger in after):
                getattr(self.session, 'set_' + trigger)(255 if trigger in after else 0)
        old, new = self.stick(before, 'left'), self.stick(after, 'left')
        if old != new:
            self.session.set_left(*new)
        old, new = self.right_stick(before, mouse_before), self.right_stick(after, self.mouse)
        if old != new:
            self.session.set_right(*new)

    def press(self, source, action):
        if source in self.held:
            return
        before = set(self.held.values())
        self.held[source] = action
        self._apply(before)

    def release(self, source):
        before = set(self.held.values())
        self.held.pop(source, None)
        self._apply(before)

    def set_mouse(self, x, y):
        """Add a mouse-aiming deflection to the right stick."""
        before, mouse_before = set(self.held.values()), self.mouse
        self.mouse = (clamp_stick(x), clamp_stick(y))
        self._apply(before, mouse_before)

    def reset(self):
        before, mouse_before = set(self.held.values()), self.mouse
        self.held.clear()
        self.mouse = (0, 0)
        self._apply(before, mouse_before)


class _CGPoint(ctypes.Structure):
    _fields_ = [('x', ctypes.c_double), ('y', ctypes.c_double)]


@functools.cache
def _quartz():
    try:
        quartz = ctypes.CDLL(ctypes.util.find_library('CoreGraphics') or
                             '/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
    except OSError:
        return None
    quartz.CGWarpMouseCursorPosition.argtypes = [_CGPoint]
    quartz.CGAssociateMouseAndMouseCursorPosition.argtypes = [ctypes.c_int]
    return quartz


def warp_cursor(point):
    """Move the pointer to a global position without an accessibility permission.

    On macOS, Qt posts a synthetic event to move the pointer, which needs one;
    CoreGraphics' warp doesn't, and reassociating ends its event suppression."""
    if sys.platform == 'darwin':
        quartz = _quartz()
        if quartz is not None:
            quartz.CGWarpMouseCursorPosition(_CGPoint(point.x(), point.y()))
            quartz.CGAssociateMouseAndMouseCursorPosition(1)
            return
    QCursor.setPos(point)


class MouseAim(QObject):
    """Turns mouse movement over the captured player into right-stick deflection.

    The pointer is hidden and returned to the middle of the video after every
    move, so it never reaches the edge of the screen. Speed sets the deflection:
    a fast flick turns fully and stopping the mouse centres the stick. Pointer
    events arrive less often than the stick updates, so each event's speed is its
    distance over the time since the previous one, held until the next event or
    for HOLD seconds. Small movements start above typical game dead zones."""

    TICK_MS = 8
    HOLD = .05
    DEAD_ZONE = .12

    def __init__(self, video, state, sensitivity=5, warp=warp_cursor, clock=time.monotonic):
        super().__init__(video)
        self.video, self.state, self.warp, self.clock = video, state, warp, clock
        # Pointer speed in pixels per second that turns the stick fully.
        self.full_speed = 6000 / max(1, min(10, sensitivity))
        self.captured = False
        self.pending = [0.0, 0.0]
        self.velocity = (0.0, 0.0)
        self.last_event = None
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(self.TICK_MS)
        self.timer.timeout.connect(self.tick)

    def centre(self):
        return self.video.mapToGlobal(QPoint(self.video.width() // 2, self.video.height() // 2))

    def capture(self):
        if self.captured:
            return
        self.captured = True
        self.pending = [0.0, 0.0]
        self.velocity, self.last_event = (0.0, 0.0), None
        self.video.setCursor(Qt.CursorShape.BlankCursor)
        self.video.setMouseTracking(True)
        self.video.grabMouse()
        self.warp(self.centre())
        self.timer.start()

    def release(self):
        if not self.captured:
            return
        self.captured = False
        self.timer.stop()
        self.video.releaseMouse()
        self.video.unsetCursor()
        self.state.set_mouse(0, 0)

    def moved(self, global_position):
        centre = self.centre()
        dx, dy = global_position.x() - centre.x(), global_position.y() - centre.y()
        if dx or dy:
            self.pending[0] += dx
            self.pending[1] += dy
            self.warp(centre)

    def tick(self):
        now = self.clock()
        dx, dy = self.pending
        self.pending = [0.0, 0.0]
        recent = self.last_event is not None and now - self.last_event < self.HOLD
        if dx or dy:
            # After a pause, assume two ticks since the last event rather than a burst.
            interval = now - self.last_event if recent else 2 * self.TICK_MS / 1000
            self.velocity = (dx / interval, dy / interval)
            self.last_event = now
        elif not recent:
            self.velocity = (0.0, 0.0)
        vx, vy = self.velocity
        speed = math.hypot(vx, vy)
        if not speed:
            self.state.set_mouse(0, 0)
            return
        amount = min(1.0, speed / self.full_speed)
        amount = self.DEAD_ZONE + (1 - self.DEAD_ZONE) * amount
        self.state.set_mouse(vx / speed * amount * STICK_MAX, vy / speed * amount * STICK_MAX)


class PointerHider(QObject):
    """In full screen, hides the pointer over the video after a few seconds without mouse use.

    Moving the mouse, clicking or scrolling shows it again; keys never do, so playing on the
    keyboard or a controller keeps it hidden. While mouse aiming has the mouse, aiming hides
    the pointer itself and this leaves it alone."""

    IDLE_MS = 3000
    ACTIVITY = {QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick, QEvent.Type.Wheel}

    def __init__(self, window, video, aim=None):
        super().__init__(window)
        self.window, self.video, self.aim = window, video, aim
        self.active = self.hidden = self.closed = False
        self.position = None  # the last pointer position, to tell real movement from a repeated event
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(self.IDLE_MS)
        self.timer.timeout.connect(self.hide)
        self.app = QApplication.instance()
        self.app.installEventFilter(self)

    def set_active(self, active):
        """Full screen turns hiding on; leaving it shows the pointer again."""
        if self.closed or active == self.active:
            return
        self.active = active
        if active:
            self.timer.start()  # someone playing on a controller may never move the mouse
        else:
            self.timer.stop()
            self.show()

    def aiming(self):
        return self.aim is not None and self.aim.captured

    def hide(self):
        if self.active and not self.hidden:
            self.hidden = True
            if not self.aiming():
                self.video.setCursor(Qt.CursorShape.BlankCursor)

    def show(self):
        if self.hidden:
            self.hidden = False
            if not self.aiming():
                self.video.unsetCursor()

    def ours(self, target):
        # Pointer events reach the window itself even where no widget tracks the mouse.
        if isinstance(target, QWidget):
            return target.window() is self.window
        return target is self.window.windowHandle()

    def eventFilter(self, target, event):
        if not self.active or event.type() not in self.ACTIVITY or not self.ours(target):
            return False
        if event.type() == QEvent.Type.MouseMove:
            position = event.globalPosition().toPoint()
            if position == self.position:
                return False  # sent again without the mouse moving, as when the window changes
            self.position = position
        self.show()
        self.timer.start()
        return False

    def close(self):
        if self.closed:
            return
        self.set_active(False)
        self.closed = True
        self.app.removeEventFilter(self)


class PlayerInputs(QObject):
    def __init__(self, window, video, session, keymap=None, command=None, mouse_aim=False, sensitivity=5):
        super().__init__(window)
        self.window, self.video = window, video
        self.keymap = keymap or default_keymap()
        self.keys, self.mouse = bindings(self.keymap)
        # Physical key -> action, learned from presses: with Shift held, Qt reports a
        # digit or punctuation key as another character, which must still find its action.
        self.physical = {}
        self.command = command or (lambda action: None)
        self.state = InputState(session)
        self.aim = MouseAim(video, self.state, sensitivity) if mouse_aim else None
        self.closed = False
        self.dialog = None
        # The box for text the PS5 asks for (text_entry.TextEntry), when the stream offers it.
        self.text_entry = None
        self.app = QApplication.instance()
        window.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        video.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.app.installEventFilter(self)

    def reset(self):
        if self.aim:
            self.aim.release()
        self.state.reset()

    def show_controls(self):
        self.reset()
        if self.dialog is None:
            self.dialog = ControlsGuide(self.window, self.keymap, self.aim is not None)
            self.dialog.finished.connect(self._return_to_video)
        self.dialog.open()
        self.dialog.resume.setFocus(Qt.FocusReason.OtherFocusReason)

    def _return_to_video(self):
        if not self.closed:
            self.window.activateWindow()
            self.video.setFocus(Qt.FocusReason.OtherFocusReason)

    def toggle_aim(self):
        if self.aim is None:
            return
        if self.aim.captured:
            self.aim.release()
        else:
            self.aim.capture()

    def fullscreen_key(self, event):
        """F11 unless it plays an action, Ctrl+Cmd+F on a Mac and Alt+Enter elsewhere."""
        key, modifiers = event.key(), event.modifiers()
        if key == Qt.Key.Key_F11 and key not in self.keys:
            return True
        if sys.platform == 'darwin':
            # Qt reports Cmd as Control and Ctrl as Meta on a Mac.
            return key == Qt.Key.Key_F and bool(modifiers & Qt.KeyboardModifier.ControlModifier) and bool(
                modifiers & Qt.KeyboardModifier.MetaModifier)
        return key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and bool(modifiers & Qt.KeyboardModifier.AltModifier)

    def eventFilter(self, target, event):
        kind = event.type()
        if self.closed:
            return False
        if kind == QEvent.Type.ApplicationDeactivate or (target == self.window and kind in (
                QEvent.Type.WindowDeactivate, QEvent.Type.Close, QEvent.Type.Hide)):
            self.reset()
            return False
        if not isinstance(target, QWidget) or target.window() != self.window:
            return False
        if self.dialog is not None and self.dialog.isVisible():
            # A modal guide never forwards a key or mouse press to the console.
            return False
        if kind == QEvent.Type.FocusOut:
            self.reset()
            return False
        if self.text_entry is not None and self.text_entry.isVisible() and kind in (
                QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return False  # keys type into the PS5's text box instead of playing actions
        if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            key, scan = event.key(), event.nativeScanCode()
            # Held keys are tracked by physical key, so a release matches its press with or without Shift.
            source = ('scan', scan) if scan else ('key', key)
            if kind == QEvent.Type.KeyRelease and source in self.state.held:
                if not event.isAutoRepeat():
                    self.state.release(source)
                return True
            if kind == QEvent.Type.KeyPress and self.fullscreen_key(event):
                if not event.isAutoRepeat():
                    self.command('fullscreen')
                return True
            if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.AltModifier):
                self.reset()
                return False
            if key in (Qt.Key.Key_F1, Qt.Key.Key_F2):
                if kind == QEvent.Type.KeyPress and not event.isAutoRepeat():
                    self.show_controls() if key == Qt.Key.Key_F1 else self.toggle_aim()
                return True
            action = self.keys.get(key)
            if scan:
                if action:
                    self.physical[scan] = action
                else:
                    action = self.physical.get(scan)
            if action in COMMANDS:
                if kind == QEvent.Type.KeyPress and not event.isAutoRepeat():
                    self.command(action)
                return True
            if action:
                if kind == QEvent.Type.KeyPress and not event.isAutoRepeat():
                    self.state.press(source, action)
                return True
            # Keep unassigned keys from the player window's own shortcuts.
            return True
        over_video = target == self.video or self.video.isAncestorOf(target)
        if kind == QEvent.Type.MouseMove and self.aim and self.aim.captured:
            self.aim.moved(event.globalPosition().toPoint())
            return True
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease) and (
                over_video or (self.aim and self.aim.captured)):
            button = event.button()
            if kind == QEvent.Type.MouseButtonPress and self.aim and not self.aim.captured:
                # The first click captures the mouse for aiming; it isn't a button press.
                self.video.setFocus(Qt.FocusReason.MouseFocusReason)
                self.aim.capture()
                return True
            action = self.mouse.get(button)
            if action:
                source = ('mouse', button)
                if kind == QEvent.Type.MouseButtonPress:
                    self.video.setFocus(Qt.FocusReason.MouseFocusReason)
                    if action in COMMANDS:
                        self.command(action)
                    else:
                        self.state.press(source, action)
                else:
                    self.state.release(source)
                return True
        return False

    def close(self):
        if self.closed:
            return
        self.reset()
        self.closed = True
        self.app.removeEventFilter(self)
