"""Controller input from other apps on this computer, without the player having focus.

While a stream is open, the player listens on a Unix socket in its copy's state
folder (the per-user one, or the app's --state-dir), so each copy streaming its
own PS5 has its own socket. Only this user can open it (mode 0600), and every line must also start
with the token in player-input.token, which changes each time the player starts.
Windows has no such sockets in Python: there the player listens on a port of
127.0.0.1 that the system picks, written to player-input.port beside the token.
Other users of the computer can reach that port, but not the token in this
user's folder, and a connection is closed at its first line without it.
A line is '<token> <command>' and the reply is one JSON line, sent once the
command has finished, so a script's presses never overlap:

  press <button> [ms]                press, then release after ms (100 by default)
  hold <button> [ms]                 hold until release, or for ms
  release <button|all>               'all' also centres both sticks
  stick <left|right> <x> <y> [ms]    x and y from -1 to 1; centred again after ms
  status

Commands play on the GUI thread through the same session calls as a controller,
so they reach the PS5 whichever app is in front. Input is never logged.
"""
import functools
import json
import os
import secrets
import socket
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal

from .inputs import BUTTONS, STICK_MAX, clamp_stick
from .native_window import window_number
from .storage import default_path

SOCKET_NAME = 'player-input.sock'
TOKEN_NAME = 'player-input.token'
PORT_NAME = 'player-input.port'
TRIGGERS = ('l2', 'r2')
CONTROL_BUTTONS = frozenset(BUTTONS | set(TRIGGERS))
STICKS = ('left', 'right')
COMMANDS = ('press', 'hold', 'release', 'stick', 'status')
PRESS_MS = 100
MAX_MS = 10000
MAX_LINE = 256
MAX_CLIENTS = 4
MAX_PENDING = 64
RATE = 100  # commands a second, across every client


class CommandError(ValueError):
    """A refused line; its text is the error code sent back."""


def _button(word):
    if word not in CONTROL_BUTTONS:
        raise CommandError('unknown_button')
    return word


def _duration(words, index, default):
    if len(words) <= index:
        return default
    try:
        value = int(words[index])
    except ValueError:
        raise CommandError('bad_duration') from None
    if not 1 <= value <= MAX_MS:
        raise CommandError('bad_duration')
    return value


def _axis(word):
    try:
        value = float(word)
    except ValueError:
        raise CommandError('bad_stick') from None
    if not -1 <= value <= 1:  # also refuses nan and inf
        raise CommandError('bad_stick')
    return value


def parse(words):
    """One command's words, without the token, as a tuple the GUI thread plays."""
    name, args = (words[0], words[1:]) if words else ('', [])
    if name == 'status' and not args:
        return ('status',)
    if name in ('press', 'hold') and 1 <= len(args) <= 2:
        return (name, _button(args[0]), _duration(args, 1, PRESS_MS if name == 'press' else None))
    if name == 'release' and len(args) == 1:
        return ('release', 'all' if args[0] == 'all' else _button(args[0]))
    if name == 'stick' and 3 <= len(args) <= 4:
        if args[0] not in STICKS:
            raise CommandError('bad_stick')
        return ('stick', args[0], _axis(args[1]), _axis(args[2]), _duration(args, 3, None))
    raise CommandError('bad_arguments' if name in COMMANDS else 'unknown_command')


@functools.cache
def error(code):
    return {'ok': False, 'error': code}


def _write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'w') as file:
        if hasattr(os, 'fchmod'):  # Windows keeps the per-user folder private by its ACL instead
            os.fchmod(file.fileno(), 0o600)
        file.write(text)


def _answers(path):
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(1)
        probe.connect(str(path))
        return True
    except OSError:
        return False
    finally:
        probe.close()


def _port_answers(folder):
    """Whether a player still listens on the port saved in folder, with the token saved there."""
    try:
        port = int((folder / PORT_NAME).read_text().strip())
        token = (folder / TOKEN_NAME).read_text().strip()
        with socket.create_connection(('127.0.0.1', port), timeout=1) as probe:
            probe.sendall((token + ' status\n').encode('ascii', 'replace'))
            return json.loads(probe.recv(4096)).get('ok') is True
    except (OSError, ValueError, AttributeError):
        return False


class ControlServer:
    """The socket side: checks the token, parses and rate-limits on its own threads."""

    def __init__(self, folder, deliver, status, clock=time.monotonic, tcp=None):
        self.folder = Path(folder)
        self.deliver, self.status, self.clock = deliver, status, clock
        # A port on this computer where there are no Unix sockets to use.
        self.tcp = (sys.platform == 'win32' or not hasattr(socket, 'AF_UNIX')) if tcp is None else tcp
        self.token = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.clients = 0
        self.allowance, self.checked = float(RATE), clock()
        self.listener = None
        self.stopping = threading.Event()

    @property
    def path(self):
        return self.folder / SOCKET_NAME

    def _start_port(self):
        saved = self.folder / PORT_NAME
        if saved.is_symlink() or saved.exists():
            if _port_answers(self.folder):
                raise OSError('Another player is already listening.')
            saved.unlink()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                # Windows lets another program take over a listening port unless it is claimed like this.
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(('127.0.0.1', 0))
            listener.listen(MAX_CLIENTS)
            listener.settimeout(0.5)
            _write_private(self.folder / TOKEN_NAME, self.token + '\n')
            _write_private(saved, f'{listener.getsockname()[1]}\n')
        except OSError:
            listener.close()
            raise
        return listener

    def start(self):
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.tcp:
            self.listener = self._start_port()
            threading.Thread(target=self._accept, name='orbit-play-control', daemon=True).start()
            return
        if self.path.is_symlink() or self.path.exists():
            if _answers(self.path):
                raise OSError('Another player is already listening.')
            self.path.unlink()
        _write_private(self.folder / TOKEN_NAME, self.token + '\n')
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self.path))
            os.chmod(self.path, 0o600)
            listener.listen(MAX_CLIENTS)
            listener.settimeout(0.5)
        except OSError:
            listener.close()
            raise
        self.listener = listener
        threading.Thread(target=self._accept, name='orbit-play-control', daemon=True).start()

    def stop(self):
        self.stopping.set()
        if self.listener is not None:
            port = self.listener.getsockname()[1] if self.tcp else None
            self.listener.close()
            self.listener = None
            if self.tcp:
                saved = self.folder / PORT_NAME
                try:
                    if saved.read_text().strip() == str(port):
                        saved.unlink()
                except OSError:
                    pass
            else:
                self.path.unlink(missing_ok=True)
            token = self.folder / TOKEN_NAME
            try:
                if token.read_text().strip() == self.token:
                    token.unlink()
            except OSError:
                pass

    def _accept(self):
        listener = self.listener
        while not self.stopping.is_set():
            try:
                client, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self.lock:
                full = self.clients >= MAX_CLIENTS
                if not full:
                    self.clients += 1
            if full:
                client.close()
                continue
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client):
        try:
            client.settimeout(30)
            buffer = b''
            while not self.stopping.is_set():
                chunk = client.recv(1024)
                if not chunk:
                    return
                buffer += chunk
                while b'\n' in buffer:
                    line, buffer = buffer.split(b'\n', 1)
                    answer = self.handle(line)
                    client.sendall((json.dumps(answer) + '\n').encode())
                    if self.tcp and answer is error('unauthorized'):
                        # The port is open to every user of this computer: one without the token
                        # doesn't get to hold one of the few connections.
                        return
                if len(buffer) > MAX_LINE:
                    client.sendall((json.dumps(error('line_too_long')) + '\n').encode())
                    return
        except OSError:
            pass
        finally:
            client.close()
            with self.lock:
                self.clients -= 1

    def _allowed(self):
        with self.lock:
            now = self.clock()
            self.allowance = min(float(RATE), self.allowance + (now - self.checked) * RATE)
            self.checked = now
            if self.allowance < 1:
                return False
            self.allowance -= 1
            return True

    def handle(self, line):
        if len(line) > MAX_LINE:
            return error('line_too_long')
        try:
            words = line.decode('ascii').split()
        except UnicodeDecodeError:
            return error('unauthorized')
        if not words or not secrets.compare_digest(words[0], self.token):
            return error('unauthorized')
        if not self._allowed():
            return error('rate_limited')
        try:
            command = parse(words[1:])
        except CommandError as refused:
            return error(str(refused))
        if command[0] == 'status':
            return {'ok': True} | self.status()
        done = threading.Event()
        if not self.deliver(command, done):
            return error('busy')
        # Timed commands answer once released, so a script's next press can't merge into this one.
        if not done.wait(MAX_MS / 1000 + 5) or self.stopping.is_set():
            return error('stopped')
        return {'ok': True}


class RemoteControl(QObject):
    """Plays the socket's commands on the stream session, on the GUI thread."""
    received = pyqtSignal(object, object)

    def __init__(self, cp_session, folder=None, window=None, tcp=None):
        super().__init__()
        self.cp = cp_session
        self.window = window
        self.window_info = {}
        self.held = set()
        self.sticks = {side: (0, 0) for side in STICKS}
        self.timers = {}  # button or stick: (QTimer, the waiting reply's event)
        self.lock = threading.Lock()
        self.pending = 0
        self.closed = False
        self.snapshot = self._describe()
        self.received.connect(self.run, Qt.ConnectionType.QueuedConnection)
        self.server = ControlServer(default_path() if folder is None else folder, self.deliver, self.status, tcp=tcp)

    def start(self):
        self.server.start()
        # The window exists once the event loop has shown it; status then names it for screenshots.
        QTimer.singleShot(0, self.refresh_window)

    def refresh_window(self):
        if self.window is not None and not self.closed:
            self.window_info = {'pid': os.getpid(), 'window': window_number(self.window),
                                'title': self.window.windowTitle()}
        with self.lock:
            self.snapshot = self._describe()

    def deliver(self, command, done):
        """From a socket thread: queue a command for the GUI thread, or refuse when full."""
        with self.lock:
            if self.closed or self.pending >= MAX_PENDING:
                return False
            self.pending += 1
        self.received.emit(command, done)
        return True

    def status(self):
        with self.lock:
            return dict(self.snapshot)

    def _describe(self):
        return {'held': sorted(self.held),
                'left': [round(value / STICK_MAX, 3) for value in self.sticks['left']],
                'right': [round(value / STICK_MAX, 3) for value in self.sticks['right']]} | self.window_info

    def run(self, command, done):
        with self.lock:
            self.pending -= 1
        if self.closed:
            done.set()
            return
        kind = command[0]
        if kind in ('press', 'hold'):
            _, button, ms = command
            self._press(button)
            self._schedule(button, ms, done, lambda: self._release(button))
        elif kind == 'release':
            if command[1] == 'all':
                self.release_all()
            else:
                self._cancel(command[1])
                self._release(command[1])
            done.set()
        elif kind == 'stick':
            _, side, x, y, ms = command
            self._stick(side, x, y)
            self._schedule(side, ms, done, lambda: self._stick(side, 0, 0))
        self.refresh_window()

    def _schedule(self, key, ms, done, finish):
        self._cancel(key)
        if ms is None:
            done.set()
            return
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.setTimerType(Qt.TimerType.PreciseTimer)

        def fire():
            if self.timers.get(key, (None,))[0] is timer:
                del self.timers[key]
            finish()
            with self.lock:
                self.snapshot = self._describe()
            done.set()
        timer.timeout.connect(fire)
        self.timers[key] = (timer, done)
        timer.start(ms)

    def _cancel(self, key):
        timer, done = self.timers.pop(key, (None, None))
        if timer is not None:
            timer.stop()
            timer.deleteLater()
            done.set()

    def _press(self, button):
        if button in self.held:
            return
        self.held.add(button)
        if button in TRIGGERS:
            getattr(self.cp, 'set_' + button)(255)
        else:
            getattr(self.cp, 'press_' + button)()

    def _release(self, button):
        if button not in self.held:
            return
        self.held.discard(button)
        if button in TRIGGERS:
            getattr(self.cp, 'set_' + button)(0)
        else:
            getattr(self.cp, 'release_' + button)()

    def _stick(self, side, x, y):
        value = (clamp_stick(x * STICK_MAX), clamp_stick(y * STICK_MAX))
        self.sticks[side] = value
        getattr(self.cp, 'set_' + side)(*value)

    def release_all(self):
        for key in list(self.timers):
            self._cancel(key)
        for button in sorted(self.held):
            self._release(button)
        for side in STICKS:
            if self.sticks[side] != (0, 0):
                self._stick(side, 0, 0)

    def close(self):
        if self.closed:
            return
        with self.lock:
            self.closed = True
        self.server.stop()
        self.release_all()
