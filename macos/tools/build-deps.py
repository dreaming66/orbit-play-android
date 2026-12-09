"""Build the engine's pinned native dependencies from source.

FFmpeg is built decode-only (H.264/HEVC decoders, no encoders, LGPL) on macOS
and Linux, instead of bundling a system FFmpeg with GPL encoders the app never
uses. Each platform's hardware decoder is enabled: VideoToolbox on macOS, Vulkan
on Linux (compiled against pinned Vulkan headers; at run time it uses the Vulkan
device the engine creates) and D3D11VA/DXVA2 on Windows. On macOS, real SDL2 is built too, because Homebrew's sdl2 formula now
installs the sdl2-compat shim, and expat for Python's XML module, because the
Python build links the system's expat, which macOS 15 has in a version too old
for it. Mac builds target MACOS_MINIMUM. The Windows FFmpeg is cross-compiled on Linux
with MinGW-w64 (--windows-ffmpeg) and handed to the engine build as a zip, in
place of the full GPL build upstream downloads; Windows SDL2 comes from vcpkg.
Sources are downloaded once and checked against locks/deps.json.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get('ORBIT_PLAY_CACHE', ROOT.parent / '.cache'))
LOCK = json.loads((ROOT / 'locks/deps.json').read_text())
SYSTEM = platform.system()
# Windows on ARM reports ARM64 even to an emulated x64 Python; build for the interpreter.
_MACHINE = sysconfig.get_platform().rsplit('-', 1)[-1] if platform.system() == 'Windows' else platform.machine()
MACHINE = {'amd64': 'x86_64', 'x64': 'x86_64', 'aarch64': 'arm64'}.get(_MACHINE.lower(), _MACHINE.lower())
# The oldest macOS the Mac app runs on. packaging/orbit-play.spec (LSMinimumSystemVersion),
# tools/setup-engine.py and link/tools/build-nodes.sh use the same; tests/test_packaging.py checks.
MACOS_MINIMUM = '15.0'
FFMPEG_FLAGS = [
    '--enable-shared', '--disable-static', '--disable-programs', '--disable-doc',
    # Nothing is picked up from the build machine unless enabled below.
    '--disable-autodetect', '--disable-everything', '--disable-network',
    '--disable-avdevice', '--disable-avfilter',
    '--enable-avcodec', '--enable-avformat', '--enable-avutil', '--enable-swscale', '--enable-swresample',
    '--enable-decoder=h264,hevc', '--enable-parser=h264,hevc',
]


def run(*args, **kwargs):
    subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def prefix():
    return CACHE / f'deps-{SYSTEM.lower()}-{MACHINE}'


def fetch(name):
    entry = LOCK[name]
    target = CACHE / 'dep-sources' / entry['url'].rsplit('/', 1)[1]
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        partial = target.with_suffix(target.suffix + '.part')
        with urllib.request.urlopen(entry['url'], timeout=120) as response, partial.open('wb') as out:
            shutil.copyfileobj(response, out)
        partial.rename(target)
    if hashlib.sha256(target.read_bytes()).hexdigest() != entry['sha256']:
        raise SystemExit(f'{target.name} does not match its pinned checksum')
    return target


def unpack(archive, name):
    folder = CACHE / 'dep-builds' / f'{name}-{SYSTEM.lower()}-{MACHINE}'
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    with tarfile.open(archive) as source:
        source.extractall(folder, filter='data')
    (inner,) = folder.iterdir()
    return inner


def stamp(name, extra=''):
    # Rebuild when the pinned source or FFmpeg's options change.
    target = MACOS_MINIMUM if SYSTEM == 'Darwin' else ''
    key = hashlib.sha256((LOCK[name]['sha256'] + ' '.join(FFMPEG_FLAGS) + extra + target).encode()).hexdigest()[:16]
    return prefix() / f'.{name}-{key}'


def vulkan_headers():
    """Headers for FFmpeg's Vulkan decoder: Ubuntu 24.04's are older than it needs."""
    target = prefix() / 'vulkan-headers'
    marker = target / '.sha256'
    wanted = LOCK['vulkan_headers']['sha256']
    if not marker.is_file() or marker.read_text() != wanted:
        source = unpack(fetch('vulkan_headers'), 'vulkan-headers')
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(source / 'include', target / 'include')
        marker.write_text(wanted)
    return target / 'include'


# Linux decodes with Vulkan.
LINUX_HARDWARE = ['--enable-vulkan', '--enable-hwaccel=h264_vulkan,hevc_vulkan']


def build_ffmpeg():
    extra = ' '.join(LINUX_HARDWARE) + ' ' + LOCK['vulkan_headers']['sha256'] if SYSTEM == 'Linux' else ''
    if stamp('ffmpeg', extra).exists():
        return
    source = unpack(fetch('ffmpeg'), 'ffmpeg')
    flags = [f'--prefix={prefix()}', *FFMPEG_FLAGS]
    if SYSTEM == 'Linux':
        flags += [*LINUX_HARDWARE, f'--extra-cflags=-I{vulkan_headers()}']
    env = dict(os.environ)
    if SYSTEM == 'Darwin':
        arch = f'-arch {MACHINE} -mmacosx-version-min={MACOS_MINIMUM}'
        flags += ['--cc=/usr/bin/clang', f'--arch={MACHINE}', f'--extra-cflags={arch}', f'--extra-ldflags={arch}',
                  # Apple's hardware decoder is part of macOS; no extra library ships.
                  '--enable-videotoolbox', '--enable-hwaccel=h264_videotoolbox,hevc_videotoolbox',
                  # Install names point at the prefix so delocate can find and bundle them.
                  f'--install-name-dir={prefix() / "lib"}']
        env['MACOSX_DEPLOYMENT_TARGET'] = MACOS_MINIMUM
    if MACHINE == 'x86_64' and not shutil.which('nasm'):
        raise SystemExit('Install nasm for FFmpeg x86 optimisations; see docs/NATIVE_ENGINE.md.')
    run('./configure', *flags, cwd=source, env=env)
    run('make', f'-j{min(os.cpu_count() or 2, 8)}', cwd=source, env=env)
    # Remove an earlier FFmpeg install so no library from other options remains.
    for pattern in ('lib/libav*', 'lib/libsw*', 'lib/pkgconfig/libav*', 'lib/pkgconfig/libsw*',
                    'include/libav*', 'include/libsw*', '.ffmpeg-*'):
        for old in prefix().glob(pattern):
            shutil.rmtree(old) if old.is_dir() and not old.is_symlink() else old.unlink()
    run('make', 'install', cwd=source, env=env)
    stamp('ffmpeg', extra).touch()


def build_sdl2():
    if stamp('sdl2').exists():
        return
    source = unpack(fetch('sdl2'), 'sdl2')
    build = source / 'build'
    run('cmake', '-S', source, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
        f'-DCMAKE_INSTALL_PREFIX={prefix()}', f'-DCMAKE_INSTALL_NAME_DIR={prefix() / "lib"}',
        f'-DCMAKE_OSX_ARCHITECTURES={MACHINE}', f'-DCMAKE_OSX_DEPLOYMENT_TARGET={MACOS_MINIMUM}',
        '-DSDL_SHARED=ON', '-DSDL_STATIC=OFF', '-DSDL_TEST=OFF')
    run('cmake', '--build', build)
    run('cmake', '--install', build)
    stamp('sdl2').touch()


def build_expat():
    """The XML library Python's XML module loads instead of the system's (tools/package.py)."""
    if stamp('expat').exists():
        return
    source = unpack(fetch('expat'), 'expat')
    build = source / 'build'
    run('cmake', '-S', source, '-B', build, '-G', 'Ninja', '-DCMAKE_BUILD_TYPE=Release',
        f'-DCMAKE_INSTALL_PREFIX={prefix()}', f'-DCMAKE_INSTALL_NAME_DIR={prefix() / "lib"}',
        f'-DCMAKE_OSX_ARCHITECTURES={MACHINE}', f'-DCMAKE_OSX_DEPLOYMENT_TARGET={MACOS_MINIMUM}',
        '-DEXPAT_SHARED_LIBS=ON', '-DEXPAT_BUILD_TOOLS=OFF', '-DEXPAT_BUILD_EXAMPLES=OFF',
        '-DEXPAT_BUILD_TESTS=OFF', '-DEXPAT_BUILD_DOCS=OFF', '-DEXPAT_BUILD_PKGCONFIG=OFF')
    run('cmake', '--build', build)
    run('cmake', '--install', build)
    stamp('expat').touch()


def build_windows_ffmpeg(output):
    """Cross-compile the decode-only FFmpeg for Windows x64 (run on Linux with MinGW-w64)."""
    source = unpack(fetch('ffmpeg'), 'ffmpeg-windows-x64')
    stage = CACHE / 'dep-builds' / 'ffmpeg-windows-x64-install'
    if stage.exists():
        shutil.rmtree(stage)
    run('./configure', f'--prefix={stage}', *FFMPEG_FLAGS, '--target-os=mingw32', '--arch=x86_64',
        '--cross-prefix=x86_64-w64-mingw32-', '--enable-w32threads',
        # Windows' own hardware decoders; no extra library ships.
        '--enable-d3d11va', '--enable-dxva2',
        '--enable-hwaccel=h264_d3d11va,h264_d3d11va2,h264_dxva2,hevc_d3d11va,hevc_d3d11va2,hevc_dxva2',
        '--extra-ldflags=-static-libgcc', cwd=source)
    run('make', f'-j{min(os.cpu_count() or 2, 8)}', cwd=source)
    run('make', 'install', cwd=source)
    # MSVC links against .lib import libraries; make them from FFmpeg's .def files.
    for definition in sorted((stage / 'lib').glob('*.def')):
        name = definition.stem.rsplit('-', 1)[0]
        run('x86_64-w64-mingw32-dlltool', '-m', 'i386:x86-64', '-d', definition,
            '-l', stage / 'lib' / f'{name}.lib', '-D', definition.stem + '.dll')
    if not (stage / 'lib/avcodec.lib').is_file():
        raise SystemExit('Windows FFmpeg build did not produce lib/avcodec.lib')
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                archive.write(path, Path(f'ffmpeg-{LOCK["ffmpeg"]["version"]}-decode-win64') / path.relative_to(stage))
    return output


def main():
    """Build what this platform needs and return the install prefix (None on Windows)."""
    if SYSTEM == 'Windows':
        return None
    prefix().mkdir(parents=True, exist_ok=True)
    build_ffmpeg()
    if SYSTEM in LOCK['sdl2']['platforms']:
        build_sdl2()
    if SYSTEM in LOCK['expat']['platforms']:
        build_expat()
    return prefix()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--windows-ffmpeg', type=Path, metavar='ZIP',
                        help='Cross-compile the Windows x64 FFmpeg into this zip (Linux only)')
    args = parser.parse_args()
    if args.windows_ffmpeg:
        print(build_windows_ffmpeg(args.windows_ffmpeg))
    else:
        print(main() or 'Windows takes its FFmpeg zip from --windows-ffmpeg and SDL2 from vcpkg.')
