"""Offline release probe. No console access or saved connection data."""
import hashlib
import json
import subprocess

from .runtime import ROOT, engine_command
from . import __version__, link


def run():
    for name in ("index.html", "style.css", "app.js", "brand/orbit-mark.png",
                 "brand/orbit-play-wordmark.png", "brand/bitpress-background.png",
                 "brand/icon.png", "fonts/PixelifySans.ttf", "fonts/OFL.txt"):
        if not (ROOT / "web" / name).is_file():
            raise RuntimeError("Missing interface resource: " + name)
    helper = ROOT / "resources" / "orbit-play.elf"
    manifest = json.loads((helper.parent / "helper.json").read_text())
    if manifest.get("version") != __version__:
        raise RuntimeError("Bundled helper version mismatch")
    if hashlib.sha256(helper.read_bytes()).hexdigest() != manifest["sha256"]:
        raise RuntimeError("Bundled helper checksum mismatch")
    # Python's XML module needs an expat with every function it calls; on a Mac the app
    # bundles one (tools/package.py, bundle_expat), as macOS 15's own is too old.
    import pyexpat
    pyexpat.ParserCreate().Parse(b"<orbit/>", True)
    result = subprocess.run(engine_command(), input='{"action":"self-test"}',
                            capture_output=True, text=True, timeout=45)
    if result.returncode:
        raise RuntimeError("Bundled engine import probe failed: " + result.stderr)
    engine = json.loads(result.stdout)
    if engine.get("engine") != "ok" or engine.get("sdl_version", 0) < 3000000:
        raise RuntimeError("Bundled controller runtime is unavailable")
    # Play away from home: the bundled Orbit Link node must run on this computer.
    node = subprocess.run([str(link.node_path()), "--version"], capture_output=True, text=True, timeout=15,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if node.returncode or not node.stdout.startswith("orbit-link-node "):
        raise RuntimeError("Bundled Orbit Link node is unavailable")
    print(json.dumps({"version": __version__, "resources": "ok", "helper_sha256": manifest["sha256"],
                      "expat": pyexpat.EXPAT_VERSION, "link": node.stdout.split()[1], **engine}))
