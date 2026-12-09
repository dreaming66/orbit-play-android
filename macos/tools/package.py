"""Build the portable Orbit Play app for this computer's platform, with no runtime downloads.

macOS (Apple Silicon or Intel) produces a .app and optional DMG, Linux (x64 or
arm64) a folder and optional AppImage, and Windows (x64) a folder and optional
zip. Run it on the target platform with the pinned environment from make setup.
"""
import argparse
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
REPOSITORY = ROOT.parent
SYSTEM = {'Darwin': 'macos', 'Linux': 'linux', 'Windows': 'windows'}.get(platform.system())
# Windows on ARM reports ARM64 even to an emulated x64 Python; build for the interpreter.
_MACHINE = sysconfig.get_platform().rsplit('-', 1)[-1] if platform.system() == 'Windows' else platform.machine()
MACHINE = {'amd64': 'x86_64', 'x64': 'x86_64', 'aarch64': 'arm64'}.get(_MACHINE.lower(), _MACHINE.lower())
TARGETS = {('macos', 'arm64'), ('macos', 'x86_64'), ('linux', 'x86_64'), ('linux', 'arm64'), ('windows', 'x86_64')}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def platform_tag():
    return f"{SYSTEM}-{'arm64' if MACHINE == 'arm64' else 'x64'}"


# Separate folders keep builds for different platforms from replacing each other.
BUILD = REPOSITORY / "build" / platform_tag()
DIST = REPOSITORY / "dist" / platform_tag()


def artifact_name(version, tag=None):
    tag = tag or platform_tag()
    suffix = {'macos': '.dmg', 'linux': '.AppImage', 'windows': '.zip'}[tag.split('-')[0]]
    return f'OrbitPlay-{version}-{tag}{suffix}'


def node_name():
    return "orbit-link-node.exe" if SYSTEM == "windows" else "orbit-link-node"


def collect_notices(notices):
    if notices.exists():
        shutil.rmtree(notices)
    notices.mkdir(parents=True)
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, notices / name)
    font_notices = notices / "third_party/pixelify-sans"
    font_notices.mkdir(parents=True)
    shutil.copy2(ROOT / "web/fonts/OFL.txt", font_notices / "OFL.txt")
    ps5_notices = REPOSITORY / "ps5" if (REPOSITORY / "ps5").is_dir() else ROOT / "licenses/ps5"
    helper_notices = notices / "third_party/orbit-play-ps5"
    helper_notices.mkdir(parents=True)
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ps5_notices / name, helper_notices / name)
    # Orbit Link: the bundled node, and the engine inside the PS5 helper.
    link_dir = REPOSITORY / "native-link" if (REPOSITORY / "native-link").is_dir() else REPOSITORY / "link"
    link_notices = notices / "third_party/orbit-link"
    link_notices.mkdir(parents=True)
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(link_dir / name, link_notices / name)
    # The Qt wheels carry only Qt's LGPL text; tools/qt-notices.py collects the
    # notices of the code inside Qt and Qt WebEngine's Chromium for this Qt version.
    qt = metadata.version("PyQt6-Qt6")
    qt_notices = ROOT / "licenses" / f"qt-{qt}-notices.txt"
    if metadata.version("PyQt6-WebEngine-Qt6") != qt or not qt_notices.is_file():
        raise SystemExit(f"No third-party notices for Qt {qt}: run tools/qt-notices.py and commit the result")
    (notices / "third_party/qt").mkdir(parents=True)
    shutil.copy2(qt_notices, notices / "third_party/qt" / qt_notices.name)
    inventory = []
    for dist in sorted(metadata.distributions(), key=lambda d: d.metadata["Name"].lower()):
        name = dist.metadata["Name"]
        inventory.append({"name": name, "version": dist.version,
                          "license": dist.metadata.get("License-Expression", dist.metadata.get("License", "")),
                          "project_urls": dist.metadata.get_all("Project-URL", [])})
        for file in dist.files or []:
            if not any(part.lower().startswith(("license", "copying", "notice")) for part in file.parts):
                continue
            source = Path(dist.locate_file(file))
            if source.is_file():
                target = notices / name / Path(*[p for p in file.parts if p not in ("..", ".")])
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    (notices / "dependencies.json").write_text(json.dumps(inventory, indent=2) + "\n")


def nest_player(app):
    """Give the Mac player an app of its own, Orbit Play Player, inside Orbit Play.app.

    The player runs the app's own program (orbit_play.runtime.engine_command). As a
    second copy of Orbit Play it shared the app's name and bundle ID, so the Dock,
    app switchers and tools that pick an app by name couldn't tell its window from
    the main one. The bundled files move into the player app, which gets its own
    copy of the launcher, and Orbit Play's Frameworks links to them: each app then
    signs with no link leaving its bundle."""
    import plistlib
    contents = app / "Contents"
    player = contents / "Helpers/Orbit Play Player.app/Contents"
    (player / "MacOS").mkdir(parents=True)
    for name in ("Frameworks", "Resources"):
        (contents / name).rename(player / name)
    info = plistlib.loads((contents / "Info.plist").read_bytes())
    (contents / "Resources").mkdir()
    shutil.copy2(player / "Resources" / info["CFBundleIconFile"], contents / "Resources")
    (contents / "Frameworks").symlink_to("Helpers/Orbit Play Player.app/Contents/Frameworks")
    shutil.copy2(contents / "MacOS" / info["CFBundleExecutable"], player / "MacOS/OrbitPlayPlayer")
    (player / "Info.plist").write_bytes(plistlib.dumps(dict(
        info, CFBundleIdentifier=info["CFBundleIdentifier"] + ".player", CFBundleName="Orbit Play Player",
        CFBundleDisplayName="Orbit Play Player", CFBundleExecutable="OrbitPlayPlayer")))
    for bundle in (player.parent, app):
        for res_bin in (player / "Resources/resources/liborbit_metal.dylib", player / "Resources/resources/OrbitPlayWeb"):
            if res_bin.is_file():
                subprocess.run(["codesign", "--force", "--sign", "-", str(res_bin)], check=True)
        subprocess.run(["codesign", "--force", "--sign", "-", str(bundle)], check=True)


def bundle_expat(app):
    """Give Python's XML module the pinned expat (tools/build-deps.py) instead of the system's.

    The Python build links the system's expat, and on macOS 15 that version lacks
    functions the module calls, so the app would not start there."""
    cache = Path(os.environ.get('ORBIT_PLAY_CACHE', ROOT.parent / '.cache'))
    library = cache / f'deps-darwin-{MACHINE}' / 'lib/libexpat.1.dylib'
    frameworks = app / "Contents/Frameworks"
    (module,) = [path for path in frameworks.rglob("pyexpat.*.so") if not path.is_symlink()]
    target = frameworks / library.name
    shutil.copy2(library.resolve(), target)
    target.chmod(0o755)
    subprocess.run(["install_name_tool", "-id", f"@rpath/{library.name}", str(target)], check=True)
    relative = os.path.relpath(frameworks, module.parent)
    subprocess.run(["install_name_tool", "-change", "/usr/lib/libexpat.1.dylib",
                    f"@loader_path/{relative}/{library.name}", str(module)], check=True)
    for path in (target, module):
        subprocess.run(["codesign", "--force", "--sign", "-", str(path)], check=True)
    linked = subprocess.run(["otool", "-L", str(module)], capture_output=True, text=True, check=True).stdout
    if "/usr/lib/libexpat" in linked:
        raise SystemExit("Python's XML module still links the system's expat")


def macos_installer(app, version, env):
    stage = BUILD / "dmg"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir()
    subprocess.run(["ditto", str(app), str(stage / app.name)], check=True)
    (stage / "Applications").symlink_to("/Applications")
    (stage / "READ ME.txt").write_text((ROOT / f'packaging/INSTALL-{SYSTEM}.txt').read_text().format(version=version))
    dmg = DIST / artifact_name(version)
    subprocess.run(["hdiutil", "create", "-ov", "-volname", "Orbit Play " + version, "-srcfolder", str(stage),
                    "-format", "UDZO", str(dmg)], check=True)
    return dmg


def linux_installer(folder, version, env):
    appdir = BUILD / "AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)
    shutil.copytree(folder, appdir / "usr/lib/orbit-play", symlinks=True)
    shutil.copy2(ROOT / "packaging/linux/orbit-play.desktop", appdir / "orbit-play.desktop")
    shutil.copy2(BUILD / "package-resources/orbit-play.png", appdir / "orbit-play.png")
    run = appdir / "AppRun"
    shutil.copy2(ROOT / "packaging/linux/AppRun", run)
    run.chmod(0o755)
    image = DIST / artifact_name(version)
    tool = os.environ.get("APPIMAGETOOL", "appimagetool")
    arch = {"arm64": "aarch64"}.get(MACHINE, MACHINE)
    runtime = ["--runtime-file", os.environ["APPIMAGE_RUNTIME"]] if os.environ.get("APPIMAGE_RUNTIME") else []
    subprocess.run([tool, "--no-appstream", *runtime, str(appdir), str(image)], env=dict(env, ARCH=arch), check=True)
    return image


def windows_installer(folder, version, env):
    archive = DIST / artifact_name(version)
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as out:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                out.write(path, Path("Orbit Play") / path.relative_to(folder))
        out.writestr("Orbit Play/READ ME.txt", (ROOT / f'packaging/INSTALL-{SYSTEM}.txt').read_text().format(version=version))
    return archive


def inno_setup(environ=None):
    """Inno Setup's compiler: ISCC from the environment, the PATH or where its installer puts it."""
    environ = os.environ if environ is None else environ
    places = [environ.get("ISCC"), shutil.which("ISCC")]
    places += [Path(environ[name]) / "Inno Setup 6/ISCC.exe" for name in ("ProgramFiles(x86)", "ProgramFiles") if environ.get(name)]
    if environ.get("LOCALAPPDATA"):
        places.append(Path(environ["LOCALAPPDATA"]) / "Programs/Inno Setup 6/ISCC.exe")
    return next((Path(place) for place in places if place and Path(place).is_file()), None)


def windows_setup(folder, version, env):
    """The setup program beside the zip: the same app folder with a Start menu entry and an
    uninstaller (packaging/windows/orbit-play.iss)."""
    compiler = inno_setup()
    if compiler is None:
        raise SystemExit("Inno Setup 6 is needed for the Windows setup program: run packaging\\windows\\"
                         "install-prerequisites.ps1, or set ISCC to ISCC.exe.")
    subprocess.run([str(compiler), "/Qp", str(ROOT / "packaging/windows/orbit-play.iss")], check=True,
                   env=dict(env, ORBIT_PLAY_VERSION=version, ORBIT_PLAY_FOLDER=str(folder), ORBIT_PLAY_OUTPUT=str(DIST),
                            ORBIT_PLAY_ICON=str(BUILD / "OrbitPlay.ico")))
    return DIST / f"OrbitPlay-{version}-{platform_tag()}-setup.exe"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--helper", type=Path, required=True, help="Prebuilt Orbit Play PS5 ELF")
    parser.add_argument("--installer", "--dmg", action="store_true",
                        help="Also build the DMG, AppImage or zip for this platform")
    parser.add_argument("--node", type=Path, help="Prebuilt Orbit Link node for this platform "
                        "(default: link/dist/node/<platform>/, from link/tools/build-nodes.sh)")
    args = parser.parse_args()
    if (SYSTEM, MACHINE) not in TARGETS:
        parser.error(f"Unsupported build platform: {platform.system()} {platform.machine()}")
    release_script = REPOSITORY / "tools/release.py"
    if release_script.is_file():
        version = runpy.run_path(str(release_script))["product_version"](REPOSITORY)
    else:
        version = (ROOT / "VERSION").read_text().strip()
    fingerprint_script = REPOSITORY / "tools/source-fingerprint.py"
    if fingerprint_script.is_file():
        # Taken before building, so the record names the source this build used.
        source = runpy.run_path(str(fingerprint_script))["fingerprint"](REPOSITORY)
    else:
        h = hashlib.sha256()
        for base in (ROOT, REPOSITORY / "native-link"):
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file():
                    continue
                rel = p.relative_to(REPOSITORY).as_posix()
                if any(s in p.parts for s in (".venv", ".cache", "build", "dist", "target", "__pycache__")):
                    continue
                h.update(rel.encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
        source = h.hexdigest()
    engine_lock = json.loads((ROOT / 'locks/engine.json').read_text())
    if metadata.version('chiaki-py') != engine_lock['version']:
        parser.error('Build the controller-state fix first: make setup (see docs/NATIVE_ENGINE.md)')
    helper = args.helper.resolve()
    data = helper.read_bytes()
    if len(data) < 64 or data[:7] != b"\x7fELF\x02\x01\x01" or struct.unpack_from("<H", data, 18)[0] != 62:
        parser.error("The helper must be a 64-bit x86 PS5 ELF")
    metadata.version("PyInstaller")
    node_candidates = [
        args.node,
        REPOSITORY / "native-link/dist/node" / platform_tag() / node_name(),
        REPOSITORY / "native-link/target/release" / node_name(),
        REPOSITORY / "link/dist/node" / platform_tag() / node_name(),
    ]
    node = next((c.resolve() for c in node_candidates if c and c.is_file()), None)
    if node is None:
        parser.error("Build the Orbit Link node first: cargo build --release -p link-node in native-link/")
    # The spec bundles this folder's node beside the app (see orbit_play/link.py).
    staged = BUILD / "link"
    if staged.exists():
        shutil.rmtree(staged)
    staged.mkdir(parents=True)
    shutil.copy2(node, staged / node_name())
    resources = BUILD / "package-resources"
    # Only current runtime assets belong in the distributable bundle. Clear
    # them before the icon step, which writes the window icon here.
    if resources.exists():
        shutil.rmtree(resources)
    resources.mkdir(parents=True)
    subprocess.run([sys.executable, str(ROOT / "tools/build-icon.py")], env=dict(os.environ, ORBIT_PLAY_BUILD=str(BUILD)), check=True)
    if SYSTEM == "macos":
        metal_src = ROOT / "native_macos/orbit_metal.mm"
        web_src = ROOT / "native_macos/OrbitPlayWeb.swift"
        if metal_src.is_file():
            subprocess.run([
                "/usr/bin/clang++", "-std=c++17", "-O2", "-shared", "-fobjc-arc",
                "-arch", MACHINE, "-mmacosx-version-min=15.0",
                "-install_name", "@rpath/liborbit_metal.dylib",
                "-framework", "AppKit", "-framework", "Metal", "-framework", "QuartzCore",
                "-framework", "CoreVideo", "-framework", "CoreFoundation", "-framework", "CoreGraphics",
                str(metal_src), "-o", str(resources / "liborbit_metal.dylib"),
            ], check=True)
        if web_src.is_file():
            swift_target = f"{'arm64' if MACHINE == 'arm64' else 'x86_64'}-apple-macos15.0"
            subprocess.run([
                "swiftc", "-O", "-target", swift_target,
                str(web_src), "-o", str(resources / "OrbitPlayWeb"),
            ], check=True)
    shutil.copy2(helper, resources / "orbit-play.elf")
    (resources / "helper.json").write_text(json.dumps({"sha256": digest(helper), "version": version, "hardware_verified": False}, indent=2) + "\n")
    collect_notices(BUILD / "notices")
    # Every bundled native library, with licence and exact source; its licence
    # files ship in notices/native and the inventory travels with the build.
    subprocess.run([sys.executable, str(ROOT / "tools/native-inventory.py"), "--notices", str(BUILD / "notices/native")],
                   check=True)
    inventory = ROOT / "locks" / f"native-{platform_tag()}.json"
    env = dict(os.environ, ORBIT_PLAY_BUILD=str(BUILD), SDL_CHECK_VERSION="0", SDL_DOWNLOAD_BINARIES="0", SDL_DOC_GENERATOR="0", SDL_FIND_BINARIES="0")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"), "packaging/orbit-play.spec"],
                   cwd=ROOT, env=env, check=True)
    dist = DIST
    if SYSTEM == "macos":
        bundle = dist / "Orbit Play.app"
        executable = bundle / "Contents/MacOS/OrbitPlay"
        bundle_expat(bundle)
        # Files built for this Mac's newer macOS, once checked against the declared one's SDK, say so too.
        runpy.run_path(str(ROOT / "tools/macos-compat.py"))["check"](bundle, retag_files=True)
        runpy.run_path(str(ROOT / "tools/verify-mac.py"))["verify_binaries"](bundle)
        nest_player(bundle)
    else:
        bundle = dist / "OrbitPlay"
        executable = bundle / ("OrbitPlay.exe" if SYSTEM == "windows" else "OrbitPlay")
    if SYSTEM == "linux":
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    with tempfile.TemporaryDirectory() as outside:
        subprocess.run([str(executable), "--self-test"], cwd=outside, env=env, check=True, timeout=120)
    if SYSTEM == "macos":
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
    shutil.copy2(helper, dist / "orbit-play.elf")
    artifacts = [dist / "orbit-play.elf"]
    if args.installer:
        build = {"macos": macos_installer, "linux": linux_installer, "windows": windows_installer}[SYSTEM]
        installers = [build(bundle, version, env)]
        if SYSTEM == "windows":
            # The zip is what the app's self-update downloads; the setup program is the same app.
            installers.append(windows_setup(bundle, version, env))
        # tools/release.py accepts a build only when this record matches the
        # release's version, app source and PS5 helper.
        shutil.copy2(inventory, dist / inventory.name)
        for installer in installers:
            (dist / (installer.name + ".build.json")).write_text(json.dumps({
                "version": version, "platform": platform_tag(), "file": installer.name,
                "sha256": digest(installer), "helper_sha256": digest(helper), "node_sha256": digest(node),
                "engine": metadata.version("chiaki-py"), "inventory_sha256": digest(inventory),
                "source_sha256": source}, indent=2) + "\n")
            artifacts.append(installer)
    (dist / "SHA256SUMS").write_text("".join(f"{digest(p)}  {p.name}\n" for p in artifacts))
    print(f"Portable {platform_tag()} build ready in {DIST.relative_to(REPOSITORY)}/. Beta validation remains in progress.")


if __name__ == "__main__":
    main()
