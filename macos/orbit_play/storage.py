"""Private, atomic storage; kept outside source and separate from Chiaki settings."""
import errno
import json
import os
from pathlib import Path
import sys
import tempfile
import threading

# events.log starts again past this size, with the file before it kept as events.log.1.
EVENTS_LIMIT = 48 * 1024


def default_path(platform=None, environ=None):
    """Per-user state folder: Application Support, %APPDATA% or XDG config."""
    platform = platform or sys.platform
    environ = os.environ if environ is None else environ
    if platform == 'darwin':
        return Path.home() / 'Library/Application Support/Orbit Play'
    if platform == 'win32':
        appdata = environ.get('APPDATA')
        return Path(appdata) / 'Orbit Play' if appdata else Path.home() / 'AppData/Roaming/Orbit Play'
    config = environ.get('XDG_CONFIG_HOME')
    # XDG requires an absolute POSIX path; ignore a relative value rather than writing beside the app.
    base = Path(config) if config and config.startswith('/') else Path.home() / '.config'
    return base / 'orbit-play'


def copy_name(path):
    """'' for the normal per-user folder, else the folder's name, so window titles tell copies apart."""
    if not path:
        return ''
    folder = Path(path).expanduser()
    try:
        if folder.resolve() == default_path().resolve():
            return ''
    except OSError:
        pass
    return folder.name


class Store:
    def __init__(self, path=None):
        if path is None:
            path = default_path()
        self.path = Path(path)
        self.path.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError("State directory must not be a symlink")
        self.path.chmod(0o700)
        self.events_lock = threading.Lock()

    def append_event(self, event):
        """Adds one line to events.log: what the app did and how it ended, kept across restarts
        for the diagnostics file. A log that can't be written never stops the app."""
        path, older = self.path / "events.log", self.path / "events.log.1"
        try:
            line = json.dumps(event, separators=(",", ":")) + "\n"
            with self.events_lock:
                if path.is_symlink():
                    return
                try:
                    if path.stat().st_size > EVENTS_LIMIT:
                        os.replace(path, older)
                except FileNotFoundError:
                    pass
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
                with os.fdopen(fd, "w") as out:
                    out.write(line)
        except (OSError, TypeError, ValueError):
            pass

    def load_events(self):
        """The saved lines, oldest first; anything that isn't a JSON object is left out.
        The caller decides which fields to believe."""
        events = []
        with self.events_lock:
            for name in ("events.log.1", "events.log"):
                path = self.path / name
                try:
                    if path.is_symlink():
                        continue
                    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as source:
                        raw = source.read(2 * EVENTS_LIMIT)
                except OSError:
                    continue
                for line in raw.splitlines():
                    try:
                        event = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(event, dict):
                        events.append(event)
        return events

    def load(self):
        try:
            # Windows has no O_NOFOLLOW, so refuse a linked file explicitly there.
            if not hasattr(os, "O_NOFOLLOW") and (self.path / "console.json").is_symlink():
                raise OSError(errno.ELOOP, "Saved state must not be a symlink")
            fd = os.open(self.path / "console.json", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return {}
        with os.fdopen(fd) as source:
            data = json.load(source)
            if not isinstance(data, dict):
                raise ValueError("Invalid saved console")
            return data

    def save(self, data):
        fd, name = tempfile.mkstemp(prefix=".console-", dir=self.path)
        try:
            with os.fdopen(fd, "w") as out:
                json.dump(data, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(name, self.path / "console.json")
        finally:
            if os.path.exists(name):
                os.unlink(name)
