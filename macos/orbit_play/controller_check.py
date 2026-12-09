"""The controller check: what this computer's controller is doing, outside a stream.

It runs as a process of its own (the app's --controller-check), so SDL's
controller calls have a main thread to themselves, away from the app's window.
It prints one line of JSON whenever what it reads changes, takes `rumble` on its
input, and ends when its input closes, as when the app quits. It reads the
controller the player would use: a DualSense before any other. Nothing it reads
is logged or kept.
"""
import ctypes
import json
import queue
import subprocess
import sys
import threading
import time

from .controls import PAD_BUTTONS

PAD_TRIGGERS = ('left_trigger', 'right_trigger')
# How often the controller is read, and how often its cable and battery are looked at again.
READS_A_SECOND = 60
DESCRIBE_EVERY = 1.0
RUMBLE_MS = 400


def pad_sources(sdl3):
    """The controller buttons of controls.PAD_BUTTONS as SDL numbers them, and the two trigger axes."""
    buttons = {name: getattr(sdl3, 'SDL_GAMEPAD_BUTTON_' + name.upper())
               for name, _, _ in PAD_BUTTONS if name not in PAD_TRIGGERS}
    return buttons, {'left_trigger': sdl3.SDL_GAMEPAD_AXIS_LEFT_TRIGGER, 'right_trigger': sdl3.SDL_GAMEPAD_AXIS_RIGHT_TRIGGER}


def kinds(sdl3):
    return {sdl3.SDL_GAMEPAD_TYPE_PS5: 'ps5', sdl3.SDL_GAMEPAD_TYPE_PS4: 'ps4', sdl3.SDL_GAMEPAD_TYPE_PS3: 'ps3',
            sdl3.SDL_GAMEPAD_TYPE_XBOX360: 'xbox', sdl3.SDL_GAMEPAD_TYPE_XBOXONE: 'xbox',
            sdl3.SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_PRO: 'switch', sdl3.SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_LEFT: 'switch',
            sdl3.SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_RIGHT: 'switch', sdl3.SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_JOYCON_PAIR: 'switch'}


def face_labels(sdl3):
    return {sdl3.SDL_GAMEPAD_BUTTON_LABEL_A: 'A', sdl3.SDL_GAMEPAD_BUTTON_LABEL_B: 'B', sdl3.SDL_GAMEPAD_BUTTON_LABEL_X: 'X',
            sdl3.SDL_GAMEPAD_BUTTON_LABEL_Y: 'Y', sdl3.SDL_GAMEPAD_BUTTON_LABEL_CROSS: 'Cross',
            sdl3.SDL_GAMEPAD_BUTTON_LABEL_CIRCLE: 'Circle', sdl3.SDL_GAMEPAD_BUTTON_LABEL_SQUARE: 'Square',
            sdl3.SDL_GAMEPAD_BUTTON_LABEL_TRIANGLE: 'Triangle'}


def text(value):
    """A controller's own name as one short line of plain text."""
    if isinstance(value, bytes):
        value = value.decode('utf-8', 'replace')
    value = ' '.join(str(value or '').split())
    return value[:80] if value.isprintable() else ''


def choose(sdl3):
    """The ID of the controller the player would read: a DualSense before others. None without one."""
    found = []
    ids = sdl3.SDL_GetGamepads(None)
    if ids:
        index = 0
        while ids[index]:
            found.append(ids[index])
            index += 1
        sdl3.SDL_free(ids)
    return next((pad for pad in found if sdl3.SDL_GetGamepadTypeForID(pad) == sdl3.SDL_GAMEPAD_TYPE_PS5),
                found[0] if found else None)


def describe(sdl3, pad, buttons):
    """What the controller is and how it is connected: looked at again now and then, since a
    cable can be plugged in and a battery runs down."""
    kind = kinds(sdl3).get(sdl3.SDL_GetGamepadType(pad), 'other')
    state = sdl3.SDL_GetGamepadConnectionState(pad)
    percent = ctypes.c_int(-1)
    sdl3.SDL_GetGamepadPowerInfo(pad, ctypes.byref(percent))
    labels = face_labels(sdl3)
    return {'name': text(sdl3.SDL_GetGamepadName(pad)), 'kind': kind,
            'connection': 'usb' if state == sdl3.SDL_JOYSTICK_CONNECTION_WIRED else
                          'wireless' if state == sdl3.SDL_JOYSTICK_CONNECTION_WIRELESS else '',
            'battery': percent.value if 0 <= percent.value <= 100 else None,
            'rumble': bool(sdl3.SDL_GetBooleanProperty(sdl3.SDL_GetGamepadProperties(pad),
                                                       sdl3.SDL_PROP_GAMEPAD_CAP_RUMBLE_BOOLEAN, False)),
            'touchpad': sdl3.SDL_GetNumGamepadTouchpads(pad) > 0,
            'labels': {name: labels[label] for name in ('south', 'east', 'west', 'north')
                       if (label := sdl3.SDL_GetGamepadButtonLabel(pad, buttons[name])) in labels}}


def read(sdl3, pad, buttons, axes):
    """What is held right now: the buttons by name, each trigger from 0 to 1 and each stick from -1 to 1."""
    def stick(x, y):
        return [round(max(-1.0, sdl3.SDL_GetGamepadAxis(pad, axis) / 32767), 2) for axis in (x, y)]
    return {'buttons': [name for name, button in buttons.items() if sdl3.SDL_GetGamepadButton(pad, button)],
            'triggers': [round(max(0, sdl3.SDL_GetGamepadAxis(pad, axes[name])) / 32767, 2) for name in PAD_TRIGGERS],
            'sticks': [stick(sdl3.SDL_GAMEPAD_AXIS_LEFTX, sdl3.SDL_GAMEPAD_AXIS_LEFTY),
                       stick(sdl3.SDL_GAMEPAD_AXIS_RIGHTX, sdl3.SDL_GAMEPAD_AXIS_RIGHTY)]}


class Check:
    """One controller at a time: found, read, and let go when it disconnects."""

    def __init__(self, sdl3, clock=time.monotonic):
        self.sdl3, self.clock = sdl3, clock
        self.buttons, self.axes = pad_sources(sdl3)
        self.pad = None
        self.described, self.described_at = None, 0.0
        self.looked_at = None

    def step(self):
        """One look at the controller: its state as the interface shows it."""
        sdl3 = self.sdl3
        sdl3.SDL_UpdateGamepads()
        now = self.clock()
        if self.pad is not None and not sdl3.SDL_GamepadConnected(self.pad):
            self.close()
        if self.pad is None:
            if self.looked_at is not None and now - self.looked_at < DESCRIBE_EVERY:
                return {'connected': False}
            self.looked_at = now
            chosen = choose(sdl3)
            self.pad = sdl3.SDL_OpenGamepad(chosen) if chosen is not None else None
            if not self.pad:
                self.pad = None
                return {'connected': False}
            self.described = None
        if self.described is None or now - self.described_at >= DESCRIBE_EVERY:
            self.described, self.described_at = describe(sdl3, self.pad, self.buttons), now
        return {'connected': True} | self.described | read(sdl3, self.pad, self.buttons, self.axes)

    def rumble(self):
        if self.pad is not None:
            self.sdl3.SDL_RumbleGamepad(self.pad, 0xc000, 0xc000, RUMBLE_MS)

    def close(self):
        if self.pad is not None:
            self.sdl3.SDL_RumbleGamepad(self.pad, 0, 0, 0)
            self.sdl3.SDL_CloseGamepad(self.pad)
        self.pad = self.described = None


class Probe:
    """The app's side: runs the check while the Controls screen is open and keeps its latest
    reading. A screen that stops asking, as when its window closes, ends the check by itself."""
    IDLE = 6

    def __init__(self, command, clock=time.monotonic):
        self.command, self.clock = command, clock
        self.lock = threading.Lock()
        self.process = None
        self.state = {'connected': False}
        self.asked = 0.0

    def start(self):
        with self.lock:
            self.asked = self.clock()
            if self.process is not None and self.process.poll() is None:
                return
            self.state = {'connected': False}
            try:
                self.process = process = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                          stderr=subprocess.DEVNULL, text=True)
            except OSError:
                self.process = None
                return
        threading.Thread(target=self._read, args=(process,), daemon=True).start()
        threading.Thread(target=self._watch, args=(process,), daemon=True).start()

    def _read(self, process):
        for line in process.stdout:
            try:
                state = json.loads(line)
            except ValueError:
                continue
            if isinstance(state, dict):
                with self.lock:
                    if self.process is process:
                        self.state = state
        with self.lock:
            if self.process is process:
                self.state = {'connected': False}

    def _watch(self, process):
        while process.poll() is None:
            time.sleep(.5)
            with self.lock:
                idle = self.process is process and self.clock() - self.asked > self.IDLE
            if idle:
                self.stop()

    def running(self):
        with self.lock:
            return self.process is not None and self.process.poll() is None

    def read(self):
        """The latest reading, for a screen that is showing it."""
        with self.lock:
            self.asked = self.clock()
            return dict(self.state, running=self.process is not None and self.process.poll() is None)

    def rumble(self):
        with self.lock:
            process = self.process
        if process is not None and process.poll() is None:
            try:
                process.stdin.write('rumble\n')
                process.stdin.flush()
            except (OSError, ValueError):
                pass

    def stop(self):
        with self.lock:
            process, self.process = self.process, None
            self.state = {'connected': False}
        if process is None:
            return
        try:
            process.stdin.close()  # the check ends with its input
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()


def run():
    from .runtime import configure_engine
    configure_engine()
    import sdl3
    # No Dock icon or menu bar for a process that only reads a controller, and readings
    # although it has no window in front.
    sdl3.SDL_SetHint(sdl3.SDL_HINT_MAC_BACKGROUND_APP, b'1')
    sdl3.SDL_SetHint(sdl3.SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS, b'1')
    if not sdl3.SDL_Init(sdl3.SDL_INIT_GAMEPAD):
        print(json.dumps({'connected': False, 'unavailable': True}), flush=True)
        return
    commands = queue.Queue()

    def listen():
        for line in sys.stdin:
            commands.put(line.strip())
        commands.put('quit')
    threading.Thread(target=listen, daemon=True).start()
    check, last = Check(sdl3), None
    try:
        while True:
            try:
                command = commands.get(timeout=1 / READS_A_SECOND)
            except queue.Empty:
                command = None
            if command == 'quit':
                return
            if command == 'rumble':
                check.rumble()
            state = check.step()
            if state != last:
                last = state
                print(json.dumps(state), flush=True)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        check.close()
        sdl3.SDL_Quit()


if __name__ == '__main__':
    run()
