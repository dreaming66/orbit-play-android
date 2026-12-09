"""Player lifecycle fixes around the pinned Chiaki display implementation."""
import ctypes
import signal
import sys
import threading
import time

from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter
from PyQt6.QtWidgets import QApplication, QGraphicsDropShadowEffect, QLabel
from chiaki_py.audio_sink import AudioSink
from chiaki_py.controller import attach_controller
from chiaki_py.gui import StreamDisplay
from chiaki_py.gui.stream import stream_display
from chiaki_py.gui.stream.stats_overlay import StatsOverlay
from chiaki_py.gui.stream.views.cpu_view import CpuVideoWidget
from dualsense_py import DualSenseController
from dualsense_py.backends import SDL3Backend
from dualsense_py.utils import get_available_controllers
from .awake import KeepAwake
from .controller_check import pad_sources
from .i18n import N_, tr
from .inputs import BUTTONS, PlayerInputs, PointerHider
from .motion import GRAVITY, REST, OrientationTracker
from .native_window import follow_spaces
from . import metal_video, window_place
from .player_ui import CREAM, INK, YELLOW, PlayerBar, pixel_font
from .remote_control import RemoteControl
from .text_entry import TextEntry
from .runtime import ROOT
from .settings import RUMBLE_SCALE, defaults, validate
from .storage import copy_name


class PolledController(DualSenseController):
    """A DualSense that the player's GUI thread reads, instead of its own thread."""

    def open(self):
        self._device_info.open()
        self._device_info.before_start()

    def poll(self):
        self._device_info.read()

    def close(self):
        self._device_info.close()

    def gamepad(self):
        """The SDL gamepad dualsense-py opened, for output and touchpad reads."""
        import sdl3
        return sdl3.SDL_GetGamepadFromID(self._device_info._orig_device_info)


# Every button chiaki_py.controller.attach_controller can press (left/right are the D-pad).
RELEASED_BUTTONS = ('cross', 'circle', 'square', 'triangle', 'up', 'down', 'left', 'right', 'l1', 'r1',
                    'l3', 'r3', 'options', 'create', 'ps', 'touchpad')
# The DualSense touchpad in Remote Play coordinates.
TOUCHPAD = (1919, 1079)
# Polls between looks for a controller while none is attached: 1 s at 250 Hz.
SCAN_POLLS = 250
# The trigger effect that releases a trigger, and its empty data.
TRIGGER_OFF = [0x05] + [0] * 10
# How far a trigger is pulled (of 32767) before it counts as pressed, when it sends a button.
TRIGGER_PRESSED = 9830


def dualsense_effect(intensity=0, triggers=None, mic_muted=None):
    """An SDL_SendGamepadEffect report for a DualSense: trigger effects or the mute light.

    `triggers` is [left type, 10 left bytes, right type, 10 right bytes], as the
    engine reports them; the layout follows SDL's DS5EffectsState_t."""
    report = bytearray(47)
    if triggers is not None:
        report[0] |= 0x04 | 0x08  # left and right trigger effects
        report[1] |= 0x40
        report[36] = intensity
        report[21:32] = bytes(triggers[:11])  # left trigger
        report[10:21] = bytes(triggers[11:22])  # right trigger
    if mic_muted is not None:
        # Only the light: byte 9 is the controller's power-save control, which would
        # mute or power down its own audio.
        report[1] |= 0x01
        report[8] = 1 if mic_muted else 0
    return bytes(report)


class Feedback(QObject):
    """Engine events arrive on its threads; SDL is only called on the GUI thread."""
    rumble = pyqtSignal(list)
    triggers = pyqtSignal(list)
    intensity = pyqtSignal(list)


class ControllerPoller(QObject):
    """Replaces Chiaki's ControllerThread, keeping all SDL controller calls on the GUI thread.

    Chiaki initialised SDL on a short-lived thread while dualsense-py polled it
    in a busy loop on another, and SDL's macOS controller callbacks run on the
    main thread. That sharing intermittently trapped the player a few seconds
    into a stream with a DualSense connected.

    It also plays the console's feedback on the controller: rumble, adaptive
    triggers and, over USB, haptics through the DualSense's audio device; reads
    the buttons through the user's layout, the sticks, motion and the touchpad's
    fingers.
    Without a controller it looks for one every second, so a controller that
    connects or reconnects during the stream is picked up."""

    # Set by Display before StreamDisplay creates and starts this reader.
    preferences = None

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.preferences = type(self).preferences or defaults()
        self.controller = self.subscriptions = None
        self.feedback = Feedback(self)
        self.feedback.rumble.connect(self.rumble)
        self.feedback.triggers.connect(self.trigger_effects)
        self.feedback.intensity.connect(self.set_intensity)
        self.engine_events = []
        self.mic_pressed = None
        self.read_extras = True
        self.touches = [None, None]
        self.sticks = [None, None]
        self.motion = None
        self.tracker = OrientationTracker()
        self.mic_light = None
        self.scan_wait = 0
        self.intensity = 0
        # Which PS5 input each controller button sends, and what the controller holds now.
        self.layout = self.preferences['pad']
        self.sources = None
        self.pad_held = set()
        self.pad_triggers = {'l2': 0, 'r2': 0}
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(4)  # 250 Hz, the DualSense's USB report rate
        self.timer.timeout.connect(self.poll)

    def start(self):
        SDL3Backend.init()
        self.attach()
        self.timer.start()

    def attach(self):
        """Read a connected controller, preferring a DualSense over others such as
        a launcher's virtual controller."""
        import sdl3
        available = get_available_controllers()
        if not available:
            return False
        chosen = next((controller for controller in available
                       if sdl3.SDL_GetGamepadTypeForID(controller._device_info._orig_device_info)
                       == sdl3.SDL_GAMEPAD_TYPE_PS5), available[0])
        self.controller = PolledController(chosen._device_info)
        # chiaki-py opens the controller and would send each button as a DualSense names
        # it, the sticks at ±1023 of the console's ±32767 (a full push moved nothing)
        # and motion in SDL's units. This reader sends all of it instead: the buttons
        # through the user's layout, the sticks and motion as chiaki-ng does.
        for subscription in attach_controller(self.controller, self.session.cp_session).values():
            subscription.dispose()
        self.subscriptions = {}
        self.tracker = OrientationTracker()
        self.read_extras = True
        self.connect_feedback()
        if self.mic_light is not None:
            self.show_mic(self.mic_light)
        return True

    def connect_feedback(self):
        cp_session = self.session.cp_session
        try:
            if self.preferences['haptics'] and self.wired():
                cp_session.connect_haptics()
            self.engine_events = [
                cp_session.on_rumble().subscribe(self.feedback.rumble.emit),
                cp_session.on_trigger_effects().subscribe(self.feedback.triggers.emit),
                cp_session.on_dualsense_intensity().subscribe(self.feedback.intensity.emit),
            ]
        except Exception:
            # Feedback is optional: the stream and its inputs keep working without it.
            self.engine_events = []

    def wired(self):
        import sdl3
        gamepad = self.controller.gamepad()
        return bool(gamepad) and sdl3.SDL_GetGamepadConnectionState(gamepad) == sdl3.SDL_JOYSTICK_CONNECTION_WIRED

    def connected(self):
        import sdl3
        gamepad = self.controller.gamepad()
        return bool(gamepad) and sdl3.SDL_GamepadConnected(gamepad)

    def scan(self):
        """Look for a controller once a second while none is attached."""
        self.scan_wait -= 1
        if self.scan_wait > 0:
            return
        self.scan_wait = SCAN_POLLS
        try:
            import sdl3
            sdl3.SDL_UpdateGamepads()  # notices controllers connected since the last look
            self.attach()
        except Exception:
            self.detach()

    def poll(self):
        if self.controller is None:
            self.scan()
            return
        try:
            self.controller.poll()
            if not self.connected():
                raise ConnectionError('The controller disconnected.')
            self.read_buttons()
            self.read_sticks()
            self.read_motion()
        except Exception:
            # A failing controller must not end the stream or leave its inputs
            # held; keyboard input keeps working.
            self.detach()
            return
        if self.read_extras:
            try:
                self.read_touchpad()
            except Exception:
                # Without touchpad fingers, buttons and sticks still work.
                self.read_extras = False

    def read_buttons(self):
        """Send each controller button as the layout assigns it. Buttons that send the same
        input hold it together; a trigger sends its depth while it is L2 or R2."""
        import sdl3
        gamepad = self.controller.gamepad()
        if not gamepad:
            return
        if self.sources is None:
            self.sources = pad_sources(sdl3)
        buttons, axes = self.sources
        held, triggers = set(), {'l2': 0, 'r2': 0}
        for name, button in buttons.items():
            action = self.layout[name]
            if action and sdl3.SDL_GetGamepadButton(gamepad, button):
                held.add(action)
        for name, axis in axes.items():
            action = self.layout[name]
            depth = max(0, sdl3.SDL_GetGamepadAxis(gamepad, axis)) if action else 0
            if action in triggers:
                triggers[action] = max(triggers[action], int(depth / 32767 * 255))
            elif depth > TRIGGER_PRESSED:
                held.add(action)
        for trigger in triggers:
            if trigger in held:
                triggers[trigger] = 255
        cp_session = self.session.cp_session
        for action in (self.pad_held - held) & BUTTONS:
            getattr(cp_session, 'release_' + action)()
        for action in (held - self.pad_held) & BUTTONS:
            getattr(cp_session, 'press_' + action)()
        if 'mic' in held and 'mic' not in self.pad_held and self.mic_pressed:
            self.mic_pressed()
        for trigger, depth in triggers.items():
            if depth != self.pad_triggers[trigger]:
                getattr(cp_session, 'set_' + trigger)(depth)
        self.pad_held, self.pad_triggers = held, triggers

    def read_sticks(self):
        """Send each stick when it moves, at the controller's full range."""
        import sdl3
        gamepad = self.controller.gamepad()
        if not gamepad:
            return
        cp_session = self.session.cp_session
        for index, (axes, send) in enumerate((
                ((sdl3.SDL_GAMEPAD_AXIS_LEFTX, sdl3.SDL_GAMEPAD_AXIS_LEFTY), cp_session.set_left),
                ((sdl3.SDL_GAMEPAD_AXIS_RIGHTX, sdl3.SDL_GAMEPAD_AXIS_RIGHTY), cp_session.set_right))):
            position = tuple(sdl3.SDL_GetGamepadAxis(gamepad, axis) for axis in axes)
            if position != self.sticks[index]:
                send(*position)
                self.sticks[index] = position

    def read_motion(self):
        """Send each new motion sample: the accelerometer in g, the gyroscope in rad/s
        and the orientation tracked from both. Controllers without motion send none."""
        import sdl3
        gamepad = self.controller.gamepad()
        accel, gyro = (ctypes.c_float * 3)(), (ctypes.c_float * 3)()
        if not (gamepad and sdl3.SDL_GetGamepadSensorData(gamepad, sdl3.SDL_SENSOR_ACCEL, accel, 3)
                and sdl3.SDL_GetGamepadSensorData(gamepad, sdl3.SDL_SENSOR_GYRO, gyro, 3)):
            return
        sample = (tuple(value / GRAVITY for value in accel), tuple(gyro))
        if sample == self.motion:
            return
        self.motion = sample
        orientation = self.tracker.update(sample[1], sample[0], time.monotonic())
        cp_session = self.session.cp_session
        cp_session.set_accelerometer(*sample[0])
        cp_session.set_gyroscope(*sample[1])
        cp_session.set_orientation(*orientation)

    def read_touchpad(self):
        import sdl3
        gamepad = self.controller.gamepad()
        if not gamepad:
            return
        cp_session = self.session.cp_session
        if sdl3.SDL_GetNumGamepadTouchpads(gamepad) < 1:
            return
        down, x, y, pressure = ctypes.c_bool(), ctypes.c_float(), ctypes.c_float(), ctypes.c_float()
        for finger in range(2):
            if not sdl3.SDL_GetGamepadTouchpadFinger(gamepad, 0, finger, ctypes.byref(down), ctypes.byref(x),
                                                      ctypes.byref(y), ctypes.byref(pressure)):
                down.value = False
            position = (round(min(max(x.value, 0), 1) * TOUCHPAD[0]), round(min(max(y.value, 0), 1) * TOUCHPAD[1]))
            touch = self.touches[finger]
            if down.value and touch is None:
                touch_id = cp_session.start_touch(*position)
                if touch_id >= 0:
                    self.touches[finger] = (touch_id, position)
            elif down.value and touch[1] != position:
                cp_session.set_touch(touch[0], *position)
                self.touches[finger] = (touch[0], position)
            elif not down.value and touch is not None:
                cp_session.stop_touch(touch[0])
                self.touches[finger] = None

    def rumble(self, strength):
        if self.controller is None:
            return
        import sdl3
        scale = RUMBLE_SCALE[self.preferences['rumble']]
        left, right = (min(65535, round(value * scale)) for value in strength[:2])
        # The console's rumble holds until it sends a change (chiaki-ng also uses 5 s);
        # rumble made from haptics repeats while active, so it stops by itself.
        from_console = len(strength) > 2 and strength[2] == 0
        sdl3.SDL_RumbleGamepad(self.controller.gamepad(), left, right, 5000 if from_console else 250)

    def set_intensity(self, value):
        self.intensity = value[0] & 0xff if value else 0

    def trigger_effects(self, effects):
        if self.controller is None or not self.preferences['triggers'] or len(effects) != 22:
            return
        self.send_effect(dualsense_effect(self.intensity, effects))

    def show_mic(self, muted):
        self.mic_light = muted  # shown again on a controller that connects later
        if self.controller is not None:
            self.send_effect(dualsense_effect(mic_muted=muted))

    def send_effect(self, report):
        import sdl3
        gamepad = self.controller.gamepad()
        if gamepad and sdl3.SDL_GetGamepadType(gamepad) in (sdl3.SDL_GAMEPAD_TYPE_PS5,):
            buffer = ctypes.create_string_buffer(report, len(report))
            sdl3.SDL_SendGamepadEffect(gamepad, buffer, len(report))

    def stop(self):
        self.timer.stop()
        self.detach()

    def detach(self):
        """Stop reading the controller, then release everything it may be holding.

        The poll timer keeps running and looks for a controller again in a second."""
        self.scan_wait = SCAN_POLLS
        for subscription in self.engine_events:
            subscription.unsubscribe()
        self.engine_events = []
        controller = self.controller
        if controller is not None:
            try:
                import sdl3
                sdl3.SDL_RumbleGamepad(controller.gamepad(), 0, 0, 0)
                self.send_effect(dualsense_effect(self.intensity, TRIGGER_OFF + TRIGGER_OFF))
            except Exception:
                pass  # The device may be gone.
        self.controller = None
        self.sticks = [None, None]
        self.pad_held, self.pad_triggers = set(), {'l2': 0, 'r2': 0}
        held_motion, self.motion = self.motion, None
        subscriptions, self.subscriptions = self.subscriptions or {}, None
        for subscription in subscriptions.values():
            subscription.dispose()
        cp_session = self.session.cp_session
        for name in RELEASED_BUTTONS:
            getattr(cp_session, 'release_' + name)()
        for finger, touch in enumerate(self.touches):
            if touch is not None:
                cp_session.stop_touch(touch[0])
                self.touches[finger] = None
        cp_session.set_left(0, 0)
        cp_session.set_right(0, 0)
        cp_session.set_l2(0)
        cp_session.set_r2(0)
        if held_motion is not None:
            # A controller at rest, as the console's own state starts.
            cp_session.set_accelerometer(0, 1, 0)
            cp_session.set_gyroscope(0, 0, 0)
            cp_session.set_orientation(*REST)
        cp_session.send_feedback_state()
        if controller is not None:
            try:
                cp_session.disconnect_haptics()
            except Exception:
                pass
            try:
                controller.close()
            except Exception:
                pass  # The device may be gone; its inputs are already released.


# StreamDisplay creates its controller reader by this module-level name.
stream_display.ControllerThread = ControllerPoller


class PlayerSound(AudioSink):
    """chiaki-py's AudioSink, with the PS5's sound on or off on this computer.

    Off, its output device is closed: the engine drops the sound nobody plays,
    keeping only the last moment, so turning it on again is soon in step. The device
    is still opened and closed on this thread only."""

    # Set by Display before StreamDisplay creates this sink.
    preferences = None

    def __init__(self, session, auto=True, device=""):
        self.on = threading.Event()
        if (type(self).preferences or defaults())['sound']:
            self.on.set()
        super().__init__(session, auto, device)

    def set_on(self, on):
        self.on.set() if on else self.on.clear()

    def run(self):
        subscription = self.session.cp_session.on_audio_frame_available().subscribe(
            lambda _: self._audio_ready.set())
        try:
            while not self._audio_ready.wait(timeout=0.5):
                if self._stop_event.is_set():
                    return
        finally:
            subscription.unsubscribe()
        try:
            while not self._stop_event.is_set() and self.session.is_active:
                if self.on.is_set() and not self._output.is_open():
                    self._output.open(self.device)
                elif not self.on.is_set() and self._output.is_open():
                    self._output.close()
                self._stop_event.wait(timeout=0.1)
        finally:
            self._output.close()


# StreamDisplay creates its audio output by this module-level name.
stream_display.AudioSink = PlayerSound


PICTURE_MODES = {'fit': Qt.AspectRatioMode.KeepAspectRatio,
                 'fill': Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                 'stretch': Qt.AspectRatioMode.IgnoreAspectRatio}
PICTURE_NAMES = {'fit': N_('Fit'), 'fill': N_('Fill'), 'stretch': N_('Stretch')}
# The mini player: this share of the screen's width, 16:9, this far from the bottom-right corner.
MINI_SHARE = 0.3
MINI_MIN_WIDTH = 384
MINI_MARGIN = 24


def picture_rect(frame, width, height, picture='fit'):
    """Where a frame of QSize `frame` is drawn in a width × height window: centred, and for fill
    larger than the window."""
    size = frame.scaled(width, height, PICTURE_MODES[picture])
    return QRect((width - size.width()) // 2, (height - size.height()) // 2, size.width(), size.height())


class ScaledVideoWidget(CpuVideoWidget):
    """Draws each frame scaled straight into the window instead of first making a scaled copy."""
    picture = 'fit'

    def paintEvent(self, a0):
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if self._image is not None:
            # Fill draws past the window's edges; the painter clips to the window.
            target = picture_rect(self._image.size(), self.width(), self.height(), self.picture)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(target, self._image)
        painter.end()


stream_display.CpuVideoWidget = ScaledVideoWidget
if sys.platform == 'darwin' and metal_video.available():
    stream_display.VulkanVideoWidget = metal_video.MetalVideoWidget


def describe_video(cp_session):
    """'HEVC HDR · Metal', 'HEVC · hardware' or 'H.264 · software', for the stream statistics."""
    try:
        codec_str = str(cp_session.get_video_profile().codec)
        codec = 'HEVC HDR' if 'HDR' in codec_str else 'HEVC' if 'H265' in codec_str else 'H.264'
        if sys.platform == 'darwin' and metal_video.available() and cp_session.has_hardware_decoder():
            return f'{codec} · Metal'
        decoder = 'hardware' if cp_session.has_hardware_decoder() else 'software'
        return f'{codec} · {decoder} decoding'
    except Exception:
        return ''


def describe_loss(cp_session):
    """'0.4% packet loss': the stream's packets lost over about the last two
    seconds, as the engine measures them."""
    try:
        return f'{max(0.0, cp_session.get_average_packet_loss()) * 100:.1f}% packet loss'
    except Exception:
        return ''


class StreamStats(StatsOverlay):
    visibility_changed = pyqtSignal(bool)

    def __init__(self, video, fps_thread, describe=lambda: '', loss=lambda: '', show_stats=True):
        super().__init__(video, fps_thread, show_stats=show_stats)
        self.describe = describe
        self.loss = loss
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setContentsMargins(0, 0, 0, 0)
        font = QFont("Menlo")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)
        self.setStyleSheet("color: rgba(255, 255, 255, 215); background: transparent;")
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(4.0)
        shadow.setOffset(1.0, 1.0)
        shadow.setColor(QColor(0, 0, 0, 220))
        self.setGraphicsEffect(shadow)

    def reposition(self) -> None:
        if self._video is None:
            return
        self.move(self._video.mapToGlobal(QPoint(8, 4)))

    def set_text(self, text: str) -> None:
        parts = [line.strip() for line in text.splitlines() if line.strip()]
        if parts and parts[0].startswith("STREAM / "):
            parts[0] = parts[0].removeprefix("STREAM / ")
        if len(parts) > 1 and "total" in parts[1]:
            parts[1] = parts[1].split("·")[0].strip()
        if len(parts) > 2:
            parts[2] = parts[2].replace(" packet loss", "")
        super().set_text(" · ".join(parts[:3]))

    def set_visible(self, visible):
        super().set_visible(visible)
        self.visibility_changed.emit(visible)

    def _on_fps(self, fps, render_time, total_time):
        lines = [f'STREAM / {fps:.0f} FPS', f'{render_time:.1f} ms render · {total_time:.1f} ms total',
                 self.loss(), self.describe()]
        self.set_text('\n'.join(line for line in lines if line))

    def paintEvent(self, event):
        QLabel.paintEvent(self, event)


class Notice(QLabel):
    """A short message over the top of the video, such as the picture mode just chosen."""

    def __init__(self, video):
        super().__init__(video)
        self.setFont(pixel_font(18))
        self.setStyleSheet(f'color: {CREAM};')
        self.setContentsMargins(18, 10, 18, 10)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)
        self.hide()

    def show_text(self, text, seconds=1.6):
        self.setText(text)
        self.adjustSize()
        self.move((self.parentWidget().width() - self.width()) // 2, 24)
        self.show()
        self.raise_()
        self.timer.start(int(seconds * 1000))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(INK))
        painter.fillRect(0, 0, 4, self.height(), QColor(YELLOW))
        painter.end()
        QLabel.paintEvent(self, event)


class Display(StreamDisplay):
    mini = None  # the normal window's saved geometry while the mini player is shown
    mini_pending = False  # going from full screen to the mini player
    remote = None
    pointer = None  # hides the mouse pointer in full screen (inputs.PointerHider)
    state_dir = None
    normal_place = None  # the window's last size and place when neither full screen, maximised nor mini
    place_timer = None
    mini_was_maximized = False

    def __init__(self, session, preferences=None, state_dir=None):
        self.preferences = preferences = validate(preferences or {})
        self.mic_on = False
        self.sound_on = preferences['sound']
        # StreamDisplay builds and starts the controller reader and audio output itself.
        ControllerPoller.preferences = PlayerSound.preferences = preferences
        super().__init__(session)
        self.controller_thread.mic_pressed = self.toggle_mic
        # A copy started with --state-dir names its folder, so each PS5's window can be told apart.
        name = copy_name(state_dir)
        self.window.setWindowTitle('Orbit Play Player' + (f' · {name}' if name else ''))
        self.window.setWindowIcon(QIcon(str(ROOT / 'web/brand/icon.png')))
        self.window.setStyleSheet('''
            QStatusBar { background: #0B0F19; color: #E2E8F0; border-top: 1px solid #1E293B; }
            QStatusBar::item { border: none; }
        ''')
        self.window.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.window.video.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.window.video.picture = preferences['picture']
        self.notice = Notice(self.window.video)
        self.window._stats_box.release()
        self.window._stats_box = StreamStats(self.window.video, self.fps_thread,
                                             lambda: describe_video(session.cp_session),
                                             lambda: describe_loss(session.cp_session),
                                             show_stats=bool(preferences.get('show_hud', True)))
        self.window._stats_box.start()
        self.inputs = PlayerInputs(self.window, self.window.video, session.cp_session,
                                   keymap=preferences['keys'], command=self.command,
                                   mouse_aim=preferences['mouse_aim'],
                                   sensitivity=preferences['mouse_sensitivity'])
        self.pointer = PointerHider(self.window, self.window.video, self.inputs.aim)
        self.text_entry = None
        if preferences['keyboard']:
            self.text_entry = TextEntry(self.window.video, session.cp_session, self.return_to_video)
            self.inputs.text_entry = self.text_entry
        self.remote = None
        if preferences['remote_control']:
            # Other apps on this computer press buttons through a private channel, whichever app has focus.
            try:
                self.remote = RemoteControl(session.cp_session, state_dir, self.window)
                self.remote.start()
            except OSError:
                self.remote = None  # another player holds this folder's socket
        bar = self.window.statusBar()
        bar.setSizeGripEnabled(False)
        self.player_bar = PlayerBar(self.window, self.inputs.show_controls, self.toggle_stats,
                                    self.toggle_mic, preferences['keys'], self.toggle_fullscreen, self.toggle_sound,
                                    self.toggle_mini)
        self.player_bar.set_sound(self.sound_on)
        self.player_bar.stats.setChecked(bool(preferences.get('show_hud', True)))
        bar.addWidget(self.player_bar, 1)
        self.window._stats_box.visibility_changed.connect(self.player_bar.stats.setChecked)
        self.was_maximized = False
        self.state_dir = state_dir
        # A move or resize counts once the window has stayed normal for a moment, so the
        # steps of going full screen or maximised are not kept as its place.
        self.place_timer = QTimer(self)
        self.place_timer.setSingleShot(True)
        self.place_timer.setInterval(500)
        self.place_timer.timeout.connect(self.note_place)
        self.restore_place()
        # Full screen also follows the window's own controls, such as the Mac's green button.
        self.window.installEventFilter(self)
        if preferences['fullscreen']:
            # Once the window is on screen, so leaving full screen goes back to its place.
            QTimer.singleShot(0, self.toggle_fullscreen)
        self.awake = KeepAwake()
        self.awake.start()
        self.window.activateWindow()
        self.window.video.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def normal(self):
        window = self.window
        return self.mini is None and not (window.isFullScreen() or window.isMaximized() or window.isMinimized())

    def note_place(self):
        if self.normal():
            self.normal_place = QRect(self.window.geometry())

    def restore_place(self):
        """Put the window where the last stream left it (window_place), if that is still on a screen."""
        window = self.window
        place = window_place.load(self.state_dir)
        screens = [(area.x(), area.y(), area.width(), area.height())
                   for area in (screen.availableGeometry() for screen in QApplication.screens())]
        if place is not None and window_place.reachable(place[0], place[1], place[2], screens):
            x, y, width, height, maximised = place
            window.setGeometry(QRect(x, y, width, height))
            self.normal_place = QRect(x, y, width, height)
            if maximised:
                window.showMaximized()
        else:
            self.note_place()

    def save_place(self):
        """Keep the normal window's size and place for the next stream."""
        window = self.window
        self.note_place()
        if self.normal_place is None:
            return
        maximised = window.isMaximized() or (window.isFullScreen() and self.was_maximized) or (
            self.mini is not None and self.mini_was_maximized)
        place = self.normal_place
        window_place.save(self.state_dir, place.x(), place.y(), place.width(), place.height(), maximised)

    def command(self, action):
        if action == 'stats':
            self.toggle_stats()
        elif action == 'mic':
            self.toggle_mic()
        elif action == 'fullscreen':
            self.toggle_fullscreen()
        elif action == 'sound':
            self.toggle_sound()
        elif action == 'picture':
            self.next_picture()
        elif action == 'mini':
            self.toggle_mini()

    def next_picture(self):
        """Fit, then fill, then stretch, for the rest of this stream."""
        video = self.window.video
        modes = list(PICTURE_MODES)
        video.picture = modes[(modes.index(video.picture) + 1) % len(modes)]
        video.update()
        self.notice.show_text(tr('PICTURE: {name}', name=tr(PICTURE_NAMES[video.picture]).upper()))

    def toggle_sound(self):
        """Play the PS5's sound on this computer, or not, for the rest of this stream."""
        self.sound_on = not self.sound_on
        self.audio_sink.set_on(self.sound_on)
        self.player_bar.set_sound(self.sound_on)
        self.window.video.setFocus(Qt.FocusReason.OtherFocusReason)

    def return_to_video(self):
        self.window.video.setFocus(Qt.FocusReason.OtherFocusReason)

    def toggle_mini(self):
        """A small window in a corner of the screen that stays above other apps, or back to the normal window."""
        if self.mini is not None:
            self.leave_mini()
        elif self.window.isFullScreen():
            # Leaving full screen takes a moment on a Mac: the mini player follows once it's done.
            self.mini_pending = True
            self.toggle_fullscreen()
        else:
            self.enter_mini()

    def enter_mini(self):
        window = self.window
        self.mini_pending = False
        self.note_place()
        self.mini_was_maximized = window.isMaximized()
        self.mini = window.saveGeometry()
        area = window.screen().availableGeometry()
        width = max(MINI_MIN_WIDTH, int(area.width() * MINI_SHARE))
        height = width * 9 // 16
        window.statusBar().hide()
        if window.isMaximized():
            window.showNormal()
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        window.setGeometry(QRect(area.right() - MINI_MARGIN - width, area.bottom() - MINI_MARGIN - height, width, height))
        self.show_window()
        follow_spaces(window, True)
        self.notice.show_text(tr('MINI PLAYER'))

    def leave_mini(self):
        window, saved = self.window, self.mini
        self.mini = None
        follow_spaces(window, False)
        window.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
        window.restoreGeometry(saved)
        window.statusBar().setVisible(not window.isFullScreen())
        self.show_window()

    def show_window(self):
        """Changing a window's flags hides it: show it again, with the video focused."""
        window = self.window
        window.show()
        window.raise_()
        window.activateWindow()
        window.video.setFocus(Qt.FocusReason.OtherFocusReason)
        if self.remote is not None:
            self.remote.refresh_window()  # the window system may have given it a new ID

    def toggle_fullscreen(self):
        window = self.window
        if self.mini is not None:
            self.leave_mini()
        if window.isFullScreen():
            window.showMaximized() if self.was_maximized else window.showNormal()
        else:
            self.was_maximized = window.isMaximized()
            window.showFullScreen()
        window.video.setFocus(Qt.FocusReason.OtherFocusReason)

    def eventFilter(self, target, event):
        if target is self.window and self.place_timer is not None and event.type() in (
                QEvent.Type.Move, QEvent.Type.Resize):
            self.place_timer.start()
        if target is self.window and event.type() == QEvent.Type.WindowStateChange:
            # The video fills the screen; the bar's shortcuts keep working.
            self.window.statusBar().setVisible(not self.window.isFullScreen() and self.mini is None)
            if self.pointer is not None:
                self.pointer.set_active(self.window.isFullScreen())
            if self.mini_pending and not self.window.isFullScreen():
                QTimer.singleShot(0, self.enter_mini)
        return False

    def toggle_stats(self):
        stats = self.window._stats_box
        stats.set_visible(not stats.visible)
        self.window.video.setFocus(Qt.FocusReason.OtherFocusReason)

    def toggle_mic(self):
        """Mute or unmute the computer's default microphone; every stream starts muted."""
        turning_on = not self.mic_on
        if turning_on and not self.mic_allowed():
            self.player_bar.mic.setChecked(False)  # the button toggles itself when clicked
            return
        self.mic_on = self.session.cp_session.set_microphone_muted(not turning_on)
        self.player_bar.set_mic(self.mic_on)
        self.player_bar.mic.setToolTip(tr('No microphone could be opened.') if turning_on and not self.mic_on else '')
        self.controller_thread.show_mic(not self.mic_on)
        self.window.video.setFocus(Qt.FocusReason.OtherFocusReason)

    def mic_allowed(self):
        """Ask for microphone access where the system requires it (macOS)."""
        try:
            from PyQt6.QtCore import QMicrophonePermission
        except ImportError:
            return True
        app = QApplication.instance()
        permission = QMicrophonePermission()
        status = app.checkPermission(permission)
        if status == Qt.PermissionStatus.Granted:
            return True
        if status == Qt.PermissionStatus.Undetermined:
            app.requestPermission(permission, lambda result: (
                self.toggle_mic() if app.checkPermission(permission) == Qt.PermissionStatus.Granted else None))
            return False
        self.player_bar.mic.setText(tr('Mic blocked'))
        self.player_bar.mic.setToolTip(tr('Allow Orbit Play under Privacy & Security → Microphone in System Settings.'))
        return False

    def close(self):
        if getattr(self, '_closed', False):
            return
        self._closed = True
        if self.state_dir and getattr(self, 'window', None) is not None:
            self.save_place()
        if getattr(self, 'awake', None):
            self.awake.stop()
        if getattr(self, 'inputs', None):
            self.inputs.close()
        if self.pointer is not None:
            self.pointer.close()
        if getattr(self, 'text_entry', None):
            self.text_entry.unsubscribe()
        if getattr(self, 'remote', None):
            self.remote.close()
        # Chiaki's frame iterator waits while the session is active. Disconnect
        # before its display joins that thread, including when video has stalled.
        self.session.disconnect()
        super().close()


def quit_on_terminate(app):
    """Stop in Orbit Play ends the player with SIGTERM: quit the event loop as closing the window does,
    so the player still lets go of the stream, the controller, the computer's sleep and its control files.
    Python only sees a signal between its own calls, so a timer gives it a moment every 200 ms."""
    if not hasattr(signal, 'SIGTERM') or sys.platform == 'win32':
        return None  # Windows ends the process outright
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    timer = QTimer(app)
    timer.timeout.connect(lambda: None)
    timer.start(200)
    return timer


def show_stream(session, preferences=None, state_dir=None):
    preferences = validate(preferences or {})
    if preferences['mouse_aim']:
        # Wayland doesn't let an app move the pointer; XWayland does for its windows.
        # Without Qt's X11 libraries, stay on Wayland: aiming is limited, the stream works.
        import os
        from chiaki_py._qt import check_qt_platform_libs, use_xwayland
        chosen = os.environ.get('QT_QPA_PLATFORM')
        use_xwayland()
        try:
            check_qt_platform_libs()
        except Exception:
            if chosen is None:
                os.environ.pop('QT_QPA_PLATFORM', None)
    app = QApplication.instance() or QApplication(['Orbit Play'])
    display = Display(session, preferences, state_dir)
    quit_on_terminate(app)
    try:
        return app.exec()
    finally:
        # Also handle application quit without a window-close event.
        display.close()
