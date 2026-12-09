"""Relocate the bundle and test its offline worker and authenticated local UI."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import runpy
import selectors
import subprocess
import tempfile
from urllib.parse import urlsplit
from macholib.MachO import MachO
from macholib.mach_o import LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX
import platform

# Every bundled binary must contain this Mac's architecture (arm64 or Intel).
ARCH = 'arm64' if platform.machine() == 'arm64' else 'x86_64'
CPU_TYPE = 0x100000c if ARCH == 'arm64' else 0x1000007


def verify_binaries(app):
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    icon_name = info.get("CFBundleIconFile", "")
    if not icon_name or Path(icon_name).name != icon_name:
        raise RuntimeError("Mac app does not declare a bundle icon")
    icon = app / "Contents/Resources" / (icon_name if icon_name.endswith('.icns') else icon_name + '.icns')
    if not icon.is_file() or icon.read_bytes()[:4] != b'icns':
        raise RuntimeError("Mac app bundle icon is missing or invalid")
    # The bundled files live in the player app inside the bundle (tools/package.py, nest_player).
    player = app / "Contents/Helpers/Orbit Play Player.app"
    resources = player / "Contents/Resources" if player.is_dir() else app / "Contents/Resources"
    window_icon = resources / "resources/orbit-play.png"
    if not window_icon.is_file() or window_icon.read_bytes()[:8] != b'\x89PNG\r\n\x1a\n':
        raise RuntimeError("Mac app runtime icon is missing or invalid")
    parts = [int(p) for p in info["LSMinimumSystemVersion"].split(".")]
    declared = tuple((parts + [0, 0])[:3])
    count = 0
    for path in (app / "Contents").rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as source:
            magic = source.read(4)
        if magic not in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xca\xfe\xba\xbe"):
            continue
        count += 1
        headers = MachO(str(path)).headers
        if not any(h.header.cputype == CPU_TYPE for h in headers):
            raise RuntimeError(f"Native binary lacks {ARCH}: " + path.name)
        for header in headers:
            for _, _, library in header.walkRelocatables():
                if library.startswith("/") and not library.startswith(("/usr/lib/", "/System/Library/")):
                    raise RuntimeError("External native dependency: " + library)
            for lc, cmd, _ in header.commands:
                if lc.cmd in (LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX):
                    value = cmd.minos if hasattr(cmd, "minos") else cmd.version
                    minimum = (value >> 16, (value >> 8) & 255, value & 255)
                    if minimum > declared:
                        raise RuntimeError(f"{path.name} needs macOS {minimum}, above declared {declared}")
    if not count:
        raise RuntimeError("No native binaries found")
    # Each file uses only what the declared macOS offers (its SDK's list of system functions).
    runpy.run_path(str(Path(__file__).with_name("macos-compat.py")))["check"](app)
    print(f"Native dependencies: {count} binaries, {ARCH}, declared macOS minimum verified", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    args = parser.parse_args()
    source = args.app.resolve()
    verify_binaries(source)
    project = Path(__file__).resolve().parents[2]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("PYTHON", "DYLD_", "_PYI_", "SDL_", "QT_"))}
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    with tempfile.TemporaryDirectory(prefix="orbit-play-portable-") as temporary:
        root = Path(temporary).resolve()
        app = root / "Orbit Play.app"
        subprocess.run(["ditto", str(source), str(app)], check=True)
        executable = app / "Contents/MacOS/OrbitPlay"
        # Neither Python nor native dependencies can read the development
        # environment or reach the network during this relocated import probe.
        profile = ('(version 1)(allow default)(deny network*)'
                   '(deny file-read* (subpath ' + json.dumps(str(project)) + ')'
                   ' (subpath "/opt/homebrew") (subpath "/usr/local"))')
        probe = subprocess.run(["/usr/bin/sandbox-exec", "-p", profile, str(executable), "--self-test"],
                               cwd=root, env=env, capture_output=True, text=True, timeout=60)
        if probe.returncode:
            raise RuntimeError("Isolated bundle probe failed:\n" + probe.stdout + probe.stderr)
        result = json.loads(probe.stdout)
        print("Relocated offline engine:", result["engine"], flush=True)
        process = subprocess.Popen([str(executable), "--headless", "--no-open", "--port", "0",
                                    "--state-dir", str(root / "state")],
                                   cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                if not selector.select(20):
                    raise RuntimeError("The relocated app did not start its local server")
                line = process.stdout.readline().strip()
            if not line.startswith("Orbit Play: "):
                raise RuntimeError("The relocated app did not return a local server address")
            url = urlsplit(line.removeprefix("Orbit Play: "))
            if url.hostname != "127.0.0.1":
                raise RuntimeError("The interface must bind to loopback")

            def request(path, token=False):
                connection = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
                headers = {"Authorization": "Bearer " + url.fragment} if token else {}
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                data = response.read()
                connection.close()
                return response.status, data

            status, page = request("/")
            assert status == 200 and b"Orbit Play" in page, "Packaged UI is unavailable"
            assert request("/api/state")[0] == 401, "State must require authentication"
            status, state = request("/api/state", True)
            assert status == 200 and json.loads(state)["stage"] == "find", "Clean start failed"
            assert request("/api/helper")[0] == 401, "Helper download must require authentication"
            status, helper = request("/api/helper", True)
            assert status == 200 and hashlib.sha256(helper).hexdigest() == result["helper_sha256"], "Helper download mismatch"
            print("Relocated interface, clean state, authentication, and helper download: ok")
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()
            process.stderr.close()


if __name__ == "__main__":
    main()
