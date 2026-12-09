"""Build the pinned controller-state fix; never run this during playback.

The same pinned chiaki-py source and patch are built on macOS (Apple Silicon or
Intel), Linux (x64 or arm64) and Windows (x64). Each wheel bundles its native
libraries and is installed without dependencies: the app's runtime
requirements already list what it needs, which leaves out the CUDA extras that
upstream declares for Windows and Linux.
"""
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import subprocess
import sys
import sysconfig
import zipfile

ROOT = Path(__file__).resolve().parent.parent
# The oldest macOS the Mac app runs on, as in tools/build-deps.py.
MACOS_MINIMUM = '15.0'
CACHE = Path(os.environ.get('ORBIT_PLAY_CACHE', ROOT.parent / '.cache'))
LOCK = json.loads((ROOT / 'locks/engine.json').read_text())
SYSTEM = platform.system()
# Windows on ARM reports ARM64 even to an emulated x64 Python; build for the interpreter.
_MACHINE = sysconfig.get_platform().rsplit('-', 1)[-1] if platform.system() == 'Windows' else platform.machine()
MACHINE = {'amd64': 'x86_64', 'x64': 'x86_64', 'aarch64': 'arm64'}.get(_MACHINE.lower(), _MACHINE.lower())


def run(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def revision(path):
    return subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()


def require_tools(*tools):
    for tool in tools:
        if not shutil.which(tool):
            raise SystemExit(f'Missing native build prerequisite {tool}; see docs/NATIVE_ENGINE.md.')


def prepare_chiaki_ng(engine_dir):
    patch_name = LOCK.get('chiaki_ng_patch')
    if not patch_name:
        return
    patch = ROOT / 'patches' / patch_name
    if hashlib.sha256(patch.read_bytes()).hexdigest() != LOCK['chiaki_ng_patch_sha256']:
        raise SystemExit('chiaki-ng Orbit Link patch checksum mismatch')
    current = subprocess.check_output(['git', '-C', str(engine_dir), 'diff', '--binary', '--', 'lib/'])
    expected = patch.read_bytes().replace(b'\r\n', b'\n')
    if not current:
        run('git', '-C', engine_dir, 'apply', '--check', patch)
        run('git', '-C', engine_dir, 'apply', patch)
    elif current.replace(b'\r\n', b'\n') != expected:
        raise SystemExit('chiaki-ng source has unexpected edits; preserve and inspect them first')


def prepare_source():
    patch = ROOT / 'patches' / LOCK['patch']
    if hashlib.sha256(patch.read_bytes()).hexdigest() != LOCK['patch_sha256']:
        raise SystemExit('Native engine patch checksum mismatch')
    # One checkout per platform: CMake fetches into the source tree, so builds
    # for different platforms running at the same time must not share it.
    source = CACHE / f'chiaki-py-{SYSTEM.lower()}-{MACHINE}'
    if not source.exists():
        # CMake's FetchContent fetches the pinned chiaki-ng and its submodules.
        run('git', 'clone', '--depth', '1', '--branch', LOCK['upstream_tag'],
            LOCK['upstream_repository'], source)
    if revision(source) != LOCK['upstream_commit']:
        raise SystemExit('Native engine source revision mismatch')
    current = subprocess.check_output(['git', '-C', str(source), 'diff', '--binary'])
    # Git for Windows may check the patch out with CRLF line endings.
    expected = patch.read_bytes().replace(b'\r\n', b'\n')
    if not current:
        run('git', '-C', source, 'apply', '--check', patch)
        run('git', '-C', source, 'apply', patch)
    elif current.replace(b'\r\n', b'\n') != expected:
        raise SystemExit('Native engine source has unexpected edits; preserve and inspect them first')
    return source


def tool_python():
    venv = CACHE / f'chiaki-native-tools-{SYSTEM.lower()}-{MACHINE}'
    python = venv / ('Scripts/python.exe' if SYSTEM == 'Windows' else 'bin/python')
    if not python.exists():
        run(sys.executable, '-m', 'venv', venv)
    run(python, '-m', 'pip', 'install', '-r', ROOT / 'requirements-engine-build.txt')
    return python


def overlay(name, links):
    """An include folder of symlinks, searched with -I ahead of every -isystem path.

    Clang drops an -I that repeats an -isystem directory, so headers that must win
    over the shared Homebrew prefix are exposed through this private folder."""
    folder = CACHE / f'{name}-{SYSTEM.lower()}-{MACHINE}'
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    for link, target in links.items():
        if Path(target).exists():
            (folder / link).symlink_to(target)
    return folder


def configure_macos(python, deps):
    require_tools('git', 'cmake', 'ninja', 'pkg-config', 'brew')
    # Apple Silicon Homebrew lives in /opt/homebrew; an Intel build runs under
    # Rosetta with its own x86_64 Homebrew in /usr/local.
    prefix = subprocess.check_output(['brew', '--prefix'], text=True).strip()
    # Search OpenSSL 3 before the shared prefix: a linked openssl@4 there has
    # opaque ASN.1 types that chiaki-ng's bundled curl cannot compile against.
    # The decode-only FFmpeg and real SDL2 from build-deps.py also come first.
    openssl = f'{prefix}/opt/openssl@3'
    headers = {'openssl': f'{openssl}/include/openssl', 'SDL2': deps / 'include/SDL2'}
    headers.update({name: deps / 'include' / name for name in
                    ('libavcodec', 'libavformat', 'libavutil', 'libswscale', 'libswresample')})
    include = overlay('engine-include', headers)
    env = dict(os.environ, CPATH=f'{deps}/include:{openssl}/include:{prefix}/include',
               LIBRARY_PATH=f'{deps}/lib:{openssl}/lib:{prefix}/lib',
               PKG_CONFIG_PATH=f'{deps}/lib/pkgconfig:{openssl}/lib/pkgconfig:{prefix}/opt/protobuf/lib/pkgconfig',
               MACOSX_DEPLOYMENT_TARGET=MACOS_MINIMUM, ARCHFLAGS=f'-arch {MACHINE}',
               _PYTHON_HOST_PLATFORM=f'macosx-{MACOS_MINIMUM}-{MACHINE}')
    prefixes = [str(deps), openssl, prefix, f'{prefix}/opt/protobuf']
    if os.environ.get('ORBIT_PLAY_SDL2_PREFIX'):
        sdl = str(Path(os.environ['ORBIT_PLAY_SDL2_PREFIX']).resolve())
        prefixes.insert(0, sdl)
        env['CPATH'] = f'{sdl}/include:' + env['CPATH']
        env['LIBRARY_PATH'] = f'{sdl}/lib:' + env['LIBRARY_PATH']
        env['PKG_CONFIG_PATH'] = f'{sdl}/lib/pkgconfig:' + env['PKG_CONFIG_PATH']
        run('pkg-config', '--exact-version=2.32.10', 'sdl2', env=env)
    flags = ['-DCMAKE_C_COMPILER=/usr/bin/clang', '-DCMAKE_CXX_COMPILER=/usr/bin/clang++',
             f'-DCMAKE_OSX_ARCHITECTURES={MACHINE}', f'-DCMAKE_OSX_DEPLOYMENT_TARGET={MACOS_MINIMUM}',
             f'-DOPENSSL_ROOT_DIR={openssl}',
             # -I is searched before every -isystem path that dependencies add.
             f'-DCMAKE_C_FLAGS=-I{include}', f'-DCMAKE_CXX_FLAGS=-I{include}',
             '-DCMAKE_PREFIX_PATH=' + ';'.join(prefixes),
             f'-DCMAKE_SHARED_LINKER_FLAGS=-Wl,-rpath,{prefix}/lib',
             f'-DCMAKE_MODULE_LINKER_FLAGS=-Wl,-rpath,{prefix}/lib']
    repair = [python.parent / 'delocate-wheel', '--require-archs', MACHINE]
    return env, flags, repair


def configure_linux(python, deps):
    # Other native libraries come from the distribution; see packaging/linux/Dockerfile.
    require_tools('git', 'cmake', 'ninja', 'pkg-config', 'gcc', 'patchelf')
    env = dict(os.environ, PKG_CONFIG_PATH=f'{deps}/lib/pkgconfig:' + os.environ.get('PKG_CONFIG_PATH', ''),
               # auditwheel finds and bundles the decode-only FFmpeg from here.
               LD_LIBRARY_PATH=f'{deps}/lib:' + os.environ.get('LD_LIBRARY_PATH', ''))
    flags = ['-DCMAKE_C_COMPILER=gcc', '-DCMAKE_CXX_COMPILER=g++', f'-DCMAKE_PREFIX_PATH={deps}']
    repair = [python.parent / 'auditwheel', 'repair', '--only-plat', '--plat',
              os.environ.get('ORBIT_PLAY_MANYLINUX', f'manylinux_2_39_{platform.machine()}')]
    return env, flags, repair


def configure_windows(python, deps):
    # Run from an x64 MSVC developer prompt with vcpkg at VCPKG_ROOT, following
    # upstream's Windows workflow (clang-cl with the vcpkg toolchain).
    require_tools('git', 'cmake', 'ninja', 'clang-cl')
    vcpkg = os.environ.get('VCPKG_ROOT')
    if not vcpkg or not (Path(vcpkg) / 'scripts/buildsystems/vcpkg.cmake').is_file():
        raise SystemExit('Set VCPKG_ROOT to a bootstrapped vcpkg; see docs/NATIVE_ENGINE.md.')
    # Upstream downloads a full GPL FFmpeg build here; use the decode-only one
    # cross-compiled by build-deps.py --windows-ffmpeg instead.
    ffmpeg = CACHE / f'ffmpeg-{json.loads((ROOT / "locks/deps.json").read_text())["ffmpeg"]["version"]}-decode-win64.zip'
    if not ffmpeg.is_file():
        raise SystemExit(f'Missing {ffmpeg.name}; build it on Linux with tools/build-deps.py --windows-ffmpeg.')
    flags = [f'-DCMAKE_TOOLCHAIN_FILE={Path(vcpkg) / "scripts/buildsystems/vcpkg.cmake"}',
             # Release-only builds: upstream's x64-windows also builds every
             # dependency in debug, doubling the work and disk use.
             '-DVCPKG_TARGET_TRIPLET=x64-windows-release', '-DVCPKG_HOST_TRIPLET=x64-windows-release',
             f'-DCHIAKI_PY_FFMPEG_URL={ffmpeg.as_uri()}',
             '-DCMAKE_C_COMPILER=clang-cl', '-DCMAKE_CXX_COMPILER=clang-cl']
    build = CACHE / f'chiaki-py-{SYSTEM.lower()}-{MACHINE}'
    libraries = [build / f'build-orbit-play-{SYSTEM.lower()}-{MACHINE}/vcpkg_installed/x64-windows-release/bin', build / 'deps/bin']
    repair = [python.parent / 'delvewheel', 'repair', '--add-path', ';'.join(str(path) for path in libraries)]
    # vcpkg compiles every dependency; keep memory use within a small build VM.
    # Host tools (protoc and similar) are x64 too, so one x64 toolset builds
    # everything; Windows on ARM runs them under emulation.
    env = dict(os.environ, VCPKG_MAX_CONCURRENCY=os.environ.get('ORBIT_PLAY_JOBS', '2'),
               VCPKG_DEFAULT_HOST_TRIPLET='x64-windows-release',
               # Upstream's libplacebo step looks for meson, from the build-tools environment.
               PATH=str(python.parent) + os.pathsep + os.environ.get('PATH', ''))
    return env, flags, repair


def main():
    if (SYSTEM, MACHINE) not in {('Darwin', 'arm64'), ('Darwin', 'x86_64'), ('Linux', 'x86_64'),
                                 ('Linux', 'arm64'), ('Windows', 'x86_64')}:
        raise SystemExit(f'Unsupported engine build host: {SYSTEM} {MACHINE}')
    source = prepare_source()
    python = tool_python()
    deps = runpy.run_path(str(ROOT / 'tools/build-deps.py'))['main']()
    env, flags, repair = {'Darwin': configure_macos, 'Linux': configure_linux,
                          'Windows': configure_windows}[SYSTEM](python, deps)
    build = source / f'build-orbit-play-{SYSTEM.lower()}-{MACHINE}'
    # --fresh drops the cached configuration (toolchain, vcpkg root, tool
    # paths), as upstream does; compiled objects are still reused.
    run('cmake', '--fresh', '-S', source, '-B', build, '-G', 'Ninja',
        '-DCMAKE_POLICY_VERSION_MINIMUM=3.5', '-DCMAKE_BUILD_TYPE=Release',
        '-DCMAKE_POSITION_INDEPENDENT_CODE=ON', f'-DPython3_EXECUTABLE={sys.executable}',
        f'-DPython_EXECUTABLE={sys.executable}', f'-DPYTHON_EXECUTABLE={python}',
        f'-DCHIAKI_NG_VERSION={LOCK["chiaki_ng_commit"]}', *flags, env=env)
    if revision(source / 'libs/chiaki-ng') != LOCK['chiaki_ng_commit']:
        raise SystemExit('chiaki-ng source revision mismatch')
    prepare_chiaki_ng(source / 'libs/chiaki-ng')
    if revision(source / 'deps/pybind11') != LOCK['pybind11_commit']:
        raise SystemExit('pybind11 source revision mismatch')
    jobs = int(os.environ.get('ORBIT_PLAY_JOBS', min(os.cpu_count() or 2, 6)))
    run('cmake', '--build', build, '--target', 'chiaki-py', '--parallel', jobs, env=env)
    wheels = CACHE / f'chiaki-native-wheels-{SYSTEM.lower()}-{MACHINE}'
    raw, portable = wheels / 'raw', wheels / 'portable'
    for folder in (raw, portable):
        shutil.rmtree(folder, ignore_errors=True)
    env['SETUPTOOLS_SCM_PRETEND_VERSION'] = LOCK['version']
    run(python, '-m', 'build', '--wheel', '--outdir', raw, cwd=source, env=env)
    pattern = 'chiaki_py-' + LOCK['version'] + '-*.whl'
    built = list(raw.glob(pattern))
    if len(built) != 1:
        raise SystemExit('Expected exactly one native wheel')
    # On a Mac the libraries delocate copies in come from Homebrew, built for this Mac's
    # macOS, so it tags the wheel for that version rather than refusing MACOS_MINIMUM.
    # Packaging checks the app against the oldest macOS instead (tools/macos-compat.py).
    repair_env = {k: v for k, v in env.items() if k != 'MACOSX_DEPLOYMENT_TARGET'} if SYSTEM == 'Darwin' else env
    run(*repair, '-w', portable, built[0], env=repair_env)
    repaired = list(portable.glob(pattern))
    if len(repaired) != 1:
        raise SystemExit('Expected exactly one portable native wheel')
    with zipfile.ZipFile(repaired[0]) as wheel:
        for name in ('chiaki_py/gui/stream/stream_display.py', 'chiaki_py/lib/chiaki_py/__init__.pyi'):
            if name not in wheel.namelist():
                raise SystemExit('Native wheel is missing ' + name)
    run(sys.executable, '-m', 'pip', 'install', '--force-reinstall', '--no-deps', repaired[0])
    run(sys.executable, '-m', 'unittest', 'discover', '-s', 'tests',
        '-p', 'test_native_inputs.py', '-v', cwd=ROOT)
    print(f'Patched native engine installed for {SYSTEM} {MACHINE}; offline input regression passed.')


if __name__ == '__main__':
    main()
