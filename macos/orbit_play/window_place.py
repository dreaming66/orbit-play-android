"""Where the player window was: its last normal size and place, kept in the state folder.

The engine opens the player at the stream's own size (1920×1080 for 1080p) in the
middle of the screen. The player saves the normal window's size and place when a
stream ends and puts it back for the next one, unless that place is no longer on a
screen, as after a display is unplugged. Full screen is the separate
"Open the player in full screen" setting; a maximised window is kept as maximised.
"""
import json
import os
from pathlib import Path
import tempfile

FILE = "player-window.json"
# Smallest window kept, and how much of its top edge must be on a screen to grab it.
MIN_WIDTH, MIN_HEIGHT = 320, 180
GRAB_WIDTH, GRAB_HEIGHT = 120, 24


def load(state_dir):
    """(x, y, width, height, maximised), or None when there is nothing usable."""
    if not state_dir:
        return None
    try:
        value = json.loads((Path(state_dir) / FILE).read_text())
        place = tuple(int(value[key]) for key in ("x", "y", "width", "height"))
        maximised = value.get("maximized", False) is True
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if place[2] < MIN_WIDTH or place[3] < MIN_HEIGHT or max(place[2], place[3]) > 100000:
        return None
    return (*place, maximised)


def save(state_dir, x, y, width, height, maximised):
    """Write the place atomically; a place that can't be saved is simply not kept."""
    if not state_dir or width < MIN_WIDTH or height < MIN_HEIGHT:
        return
    folder = Path(state_dir)
    data = json.dumps({"x": x, "y": y, "width": width, "height": height, "maximized": bool(maximised)})
    try:
        handle, temporary = tempfile.mkstemp(dir=folder, prefix=".player-window-", suffix=".tmp")
        with os.fdopen(handle, "w") as out:
            out.write(data + "\n")
        os.chmod(temporary, 0o600)
        os.replace(temporary, folder / FILE)
    except OSError:
        try:
            os.unlink(temporary)
        except (OSError, UnboundLocalError):
            pass


def reachable(x, y, width, screens):
    """Whether enough of the window's top edge is on one of the screens' usable areas
    (each (x, y, width, height)) to see it and drag it."""
    for left, top, screen_width, screen_height in screens:
        across = min(x + width, left + screen_width) - max(x, left)
        down = min(y + GRAB_HEIGHT, top + screen_height) - max(y, top)
        if across >= GRAB_WIDTH and down >= GRAB_HEIGHT:
            return True
    return False
