"""Orbit Play: local PS5 pairing and playback."""
from pathlib import Path
import sys

_here = Path(__file__).resolve()
_version_root = Path(getattr(sys, "_MEIPASS", _here.parents[1] if (_here.parents[1] / "VERSION").is_file() else _here.parents[2]))
__version__ = (_version_root / "VERSION").read_text().strip()
