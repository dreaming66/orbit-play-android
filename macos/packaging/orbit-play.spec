# One PyInstaller recipe for every desktop platform; run it on the target OS
# with the pinned environment through tools/package.py.
import importlib.metadata
import os
import json
import re
from importlib.util import find_spec
from pathlib import Path
import platform
import sys
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

root = Path(SPECPATH).parent
build = Path(os.environ.get("ORBIT_PLAY_BUILD", root.parent / "build"))
os.environ.update(SDL_CHECK_VERSION="0", SDL_DOWNLOAD_BINARIES="0", SDL_DOC_GENERATOR="0", SDL_FIND_BINARIES="0")
version = (root / "VERSION").read_text().strip()
base_version = version.split("-")[0]
machine = {"amd64": "x86_64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine().lower())
datas = [(str(root / "VERSION"), "."),
         (str(root / "web"), "web"),
         (str(root / "i18n"), "i18n"),
         (str(build / "package-resources"), "resources"),
         (str(build / "notices"), "notices")]
# Only SDL's core is needed for controllers. The optional image/font/audio
# extensions have additional loader dependencies and are not used by Orbit Play.
sdl_library = {"darwin": "libSDL3.dylib", "win32": "SDL3.dll"}.get(sys.platform, "libSDL3.so")
sdl_bin = Path(find_spec("sdl3").origin).parent / "bin"
controller = build / "controller"
controller.mkdir(parents=True, exist_ok=True)
metadata = json.loads((sdl_bin / "metadata.json").read_text())
metadata.update(files=["./" + sdl_library], repair=False, find=False)
(controller / "metadata.json").write_text(json.dumps(metadata))
datas += [(str(controller / "metadata.json"), "sdl3/bin")]
# Upstream also declares CUDA packages for Windows and Linux, which are
# deliberately not installed; copy metadata for the dependencies present.
datas += copy_metadata("chiaki-py")
for requirement in importlib.metadata.requires("chiaki-py") or []:
    try:
        datas += copy_metadata(re.split(r"[\s;<>=!~\[(]", requirement, maxsplit=1)[0], recursive=True)
    except importlib.metadata.PackageNotFoundError:
        pass
binaries = [(str(sdl_bin / sdl_library), "sdl3/bin")]
# auditwheel (Linux) and delvewheel (Windows) put the engine's native libraries
# in chiaki_py.libs. List them explicitly: PyInstaller skips some X11 libraries,
# such as libxcb-dri3, when it only discovers them as dependencies.
engine_libs = Path(find_spec("chiaki_py").origin).parent.parent / "chiaki_py.libs"
if engine_libs.is_dir():
    binaries += [(str(path), "chiaki_py.libs") for path in sorted(engine_libs.iterdir()) if path.is_file()]
# Orbit Link's computer node for play away from home, staged by tools/package.py.
binaries += [(str(path), "link") for path in sorted((build / "link").glob("orbit-link-node*"))]
hiddenimports = collect_submodules("sdl3") + ["orbit_play.engine", "orbit_play.selftest", "orbit_play.controller_check", "orbit_play.metal_video", "_cffi_backend"]
excludes = [
    "chiaki_py.psn", "chiaki_py.gui.stream.views.cuda_view", "tkinter",
    "PyQt6.QtWebEngineWidgets", "PyQt6.QtWebEngineCore", "PyQt6.QtWebEngineQuick",
    "PyQt6.QtQuick", "PyQt6.QtQuickWidgets", "PyQt6.QtQuick3D",
    "PyQt6.QtQml", "PyQt6.QtPdf", "PyQt6.QtShaderTools",
    "PyQt6.QtMultimedia", "PyQt6.QtMultimediaWidgets", "PyQt6.QtSvg", "PyQt6.QtSvgWidgets",
    "PyQt6.QtWebChannel", "PyQt6.QtPositioning", "PyQt6.QtSensors",
    "PyQt6.QtBluetooth", "PyQt6.QtNfc", "PyQt6.QtSerialPort", "PyQt6.QtTest",
]
a = Analysis([str(root / "tools/entry.py")], pathex=[str(root)],
             binaries=binaries, datas=datas, hiddenimports=hiddenimports,
             excludes=excludes,
             noarchive=False, optimize=1)
pyz = PYZ(a.pure)
icon = {"darwin": str(build / "OrbitPlay.icns"), "win32": str(build / "OrbitPlay.ico")}.get(sys.platform)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OrbitPlay", icon=icon,
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False,
          target_arch=machine if sys.platform == "darwin" else None,
          codesign_identity=None, entitlements_file=None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="OrbitPlay")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Orbit Play.app", bundle_identifier="org.orbitstore.play",
                 icon=icon, version=base_version, info_plist={
                     "CFBundleName": "Orbit Play",
                     "CFBundleDisplayName": "Orbit Play",
                     "CFBundleShortVersionString": base_version,
                     "CFBundleVersion": version.replace("-alpha.", "a").replace("-beta.", "b").replace("-rc.", "fc"),
                     "NSHighResolutionCapable": True,
                     "LSMinimumSystemVersion": "15.0",
                     "NSLocalNetworkUsageDescription": "Connect directly to your PS5 on your local network.",
                     "NSMicrophoneUsageDescription": "Send your voice to the PS5 when you turn on the microphone in the player.",
                 })
