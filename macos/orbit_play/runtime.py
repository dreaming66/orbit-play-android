"""Paths and worker commands shared by source and portable builds."""
import os
from pathlib import Path
import sys

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def engine_command():
    if getattr(sys, "frozen", False):
        # On a Mac the player is an app of its own, Orbit Play Player (see
        # tools/package.py), so its window isn't a second copy of Orbit Play.
        player = Path(sys.executable).parent.parent / "Helpers/Orbit Play Player.app/Contents/MacOS/OrbitPlayPlayer"
        if sys.platform == "darwin" and player.is_file():
            return [str(player), "--engine"]
        return [sys.executable, "--engine"]
    return [sys.executable, "-m", "orbit_play.engine"]


def check_command():
    """The controller check (controller_check.py), as a process of its own."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--controller-check"]
    return [sys.executable, "-m", "orbit_play.controller_check"]


def configure_engine():
    # Never download code or search Homebrew while opening a stream.
    for name in ("SDL_CHECK_VERSION", "SDL_DOWNLOAD_BINARIES", "SDL_DOC_GENERATOR", "SDL_FIND_BINARIES"):
        os.environ[name] = "0"
    os.environ["SDL_LOG_LEVEL"] = "2"
    # SDL would turn SIGTERM into a quit event nobody reads, so stopping a stream
    # waited for the forced kill; let the default handler end the player.
    os.environ["SDL_NO_SIGNAL_HANDLERS"] = "1"
    # Load the bundled SDL3 as is. PySDL3's metadata check compares against the
    # processor, not this process: on Windows on ARM it would delete the x64
    # libraries of an x64 build and try to download others.
    os.environ["SDL_DISABLE_METADATA"] = "1"
    if getattr(sys, "frozen", False):
        os.environ["SDL_BINARY_PATH"] = str(ROOT / "sdl3" / "bin")
