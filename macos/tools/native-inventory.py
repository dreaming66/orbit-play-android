"""Record every native library shipped with the engine, with its licence and exact source.

Run on each build platform after tools/setup-engine.py; tools/package.py does.
Writes locks/native-<platform>.json. With --notices DIR, also copies each
library's licence files there, so they ship in the app's notices.

Sources are recorded per origin: the pinned FFmpeg and SDL builds from
locks/deps.json, Homebrew packages on macOS, Ubuntu source packages on Linux
(apt-get source --print-uris; needs deb-src), vcpkg ports on Windows (their SBOM)
and the engine itself. tools/source-bundle.py downloads the copyleft ones.
"""
import argparse
from importlib import metadata
from importlib.util import find_spec
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sysconfig

ROOT = Path(__file__).resolve().parent.parent
CACHE = Path(os.environ.get('ORBIT_PLAY_CACHE', ROOT.parent / '.cache'))
SYSTEM = platform.system()
_MACHINE = sysconfig.get_platform().rsplit('-', 1)[-1] if SYSTEM == 'Windows' else platform.machine()
MACHINE = {'amd64': 'x86_64', 'x64': 'x86_64', 'aarch64': 'arm64'}.get(_MACHINE.lower(), _MACHINE.lower())
TAG = {'Darwin': 'macos', 'Linux': 'linux', 'Windows': 'windows'}[SYSTEM] + ('-arm64' if MACHINE == 'arm64' else '-x64')
DEPS = json.loads((ROOT / 'locks/deps.json').read_text())
ENGINE = json.loads((ROOT / 'locks/engine.json').read_text())
LICENCE_FILE = re.compile(r'^(licen[cs]e|copying|notice|copyright|patents)', re.I)
FFMPEG = re.compile(r'^(lib)?(avcodec|avformat|avutil|swscale|swresample)\b')
# vcpkg ports whose metadata declares no licence; values from each upstream's licence file.
VCPKG_LICENCES = {
    'glslang': 'BSD-3-Clause AND BSD-2-Clause AND MIT AND Apache-2.0 AND GPL-3.0-or-later WITH Bison-exception-2.2',
    'miniupnpc': 'BSD-3-Clause', 'spirv-headers': 'MIT', 'vulkan-loader': 'Apache-2.0',
    'vulkan': 'NONE (vcpkg meta-port without code of its own)',
}


def run(*args):
    return subprocess.run([str(arg) for arg in args], check=True, capture_output=True, text=True).stdout


def engine_libraries():
    package = Path(find_spec('chiaki_py').origin).parent
    folder = package / '.dylibs' if SYSTEM == 'Darwin' else package.parent / 'chiaki_py.libs'
    return sorted(path.name for path in folder.iterdir() if path.is_file())


def original_name(name):
    """Undo the hash that auditwheel (Linux) and delvewheel (Windows) add to bundled names."""
    if SYSTEM == 'Windows':
        return re.sub(r'-[0-9a-f]{32}(?=\.dll$)', '', name)
    if SYSTEM == 'Linux':
        return re.sub(r'-[0-9a-f]{8}(?=\.)', '', name, count=1)
    return name


def pinned(name, files):
    entry = DEPS[name]
    return {'name': name, 'version': entry['version'], 'licence': entry['license'], 'origin': 'pinned',
            'files': files, 'source': [{'url': entry['url'], 'sha256': entry['sha256']}]}


def engine_entry():
    checkout = CACHE / f'chiaki-py-{SYSTEM.lower()}-{MACHINE}'
    submodules = []
    chiaki_ng = checkout / 'libs/chiaki-ng'
    if (chiaki_ng / '.git').exists():
        for line in run('git', '-C', chiaki_ng, 'submodule', 'status', '--recursive').splitlines():
            if line.startswith('-'):
                continue  # Not checked out, so not part of the build (Android, Switch, tests).
            commit, path = line[1:].split()[:2]
            url = run('git', '-C', chiaki_ng / path, 'config', '--get', 'remote.origin.url').strip()
            submodules.append({'repository': url.removesuffix('.git'), 'commit': commit, 'path': f'libs/chiaki-ng/{path}'})
    return {'name': 'chiaki-py', 'version': ENGINE['version'], 'licence': 'AGPL-3.0-only', 'origin': 'engine',
            'files': [], 'source': [
                {'repository': ENGINE['upstream_repository'].removesuffix('.git'), 'commit': ENGINE['upstream_commit']},
                {'repository': 'https://github.com/streetpea/chiaki-ng', 'commit': ENGINE['chiaki_ng_commit'],
                 'path': 'libs/chiaki-ng'},
                {'repository': 'https://github.com/pybind/pybind11', 'commit': ENGINE['pybind11_commit'],
                 'path': 'deps/pybind11'},
                *submodules,
                {'patch': f'app/patches/{ENGINE["patch"]}', 'sha256': ENGINE['patch_sha256']}]}


def copy_licences(entry, folders, notices):
    """Copy licence files found in the given folders into notices/<library name>."""
    if not notices:
        return
    target = notices / entry['name']
    for folder in folders:
        folder = Path(folder)
        candidates = [folder] if folder.is_file() else (sorted(folder.iterdir()) if folder.is_dir() else [])
        for path in candidates:
            if path.is_file() and (folder.is_file() or LICENCE_FILE.match(path.name)):
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target / path.name)


def pinned_licences(name):
    builds = CACHE / 'dep-builds'
    return [inner for folder in builds.glob(f'{name}-*') for inner in folder.iterdir() if inner.is_dir()]


def macos(notices):
    prefix = Path(run('brew', '--prefix').strip())
    deps = CACHE / f'deps-darwin-{MACHINE}' / 'lib'
    groups, entries = {}, []
    for name in engine_libraries():
        if (deps / name).exists():
            groups.setdefault('sdl2' if name.startswith('libSDL2') else 'ffmpeg', []).append(name)
            continue
        hits = [path.resolve() for path in prefix.glob(f'opt/*/lib/{name}')]
        cellar = next((hit for hit in hits if 'Cellar' in hit.parts), None)
        if cellar is None:
            raise SystemExit(f'Cannot tell which Homebrew package provides {name}')
        parts = cellar.parts
        formula, version = parts[parts.index('Cellar') + 1], parts[parts.index('Cellar') + 2]
        groups.setdefault((formula, version), []).append(name)
    for key, files in sorted(groups.items(), key=str):
        if isinstance(key, str):
            entry = pinned(key, files)
            copy_licences(entry, pinned_licences(key), notices)
            entries.append(entry)
            continue
        formula, version = key
        info = json.loads(run('brew', 'info', '--json=v2', formula))['formulae'][0]
        url = info['urls']['stable']['url']
        current = info['versions']['stable']
        # Homebrew does not record the formula revision a bottle came from; the
        # installed version's archive is the current URL with that version.
        installed = version.split('_')[0]
        source = {'url': url.replace(current, installed) if current != installed else url}
        if current == installed and info['urls']['stable'].get('checksum'):
            source['sha256'] = info['urls']['stable']['checksum']
        entry = {'name': formula, 'version': version, 'licence': info.get('license') or 'NOASSERTION',
                 'origin': 'homebrew', 'files': files, 'homepage': info.get('homepage'), 'source': [source]}
        copy_licences(entry, [prefix / 'Cellar' / formula / version, prefix / 'Cellar' / formula / version / 'share/doc' / formula], notices)
        entries.append(entry)
    # Python's XML module loads the pinned expat in place of the system's (tools/package.py, bundle_expat).
    entry = pinned('expat', ['libexpat.1.dylib'])
    copy_licences(entry, pinned_licences('expat'), notices)
    entries.append(entry)
    return entries


def debian_licence(package):
    """The 'Files: *' licence of a DEP-5 copyright file, or its first licence."""
    path = Path('/usr/share/doc') / package.split(':')[0] / 'copyright'
    if not path.exists():
        return 'NOASSERTION', None
    text = path.read_text(errors='replace')
    stanza = re.search(r'^Files:\s*\*\s*$(.*?)(?:^\s*$|\Z)', text, re.M | re.S)
    match = re.search(r'^License:\s*(.+)$', stanza.group(1) if stanza else text, re.M)
    if match:
        return match.group(1).strip(), path
    # Not machine-readable: flag any GNU licence so its source is bundled.
    mentions = re.search(r'GNU (Lesser |Library )?General Public|\bL?GPL', text)
    return ('see copyright file (mentions GPL)' if mentions else 'see copyright file'), path


def linux(notices):
    deps = CACHE / f'deps-linux-{MACHINE}' / 'lib'
    groups, entries = {}, []
    for bundled in engine_libraries():
        name = original_name(bundled)
        if FFMPEG.match(name) and (deps / name).exists():
            groups.setdefault('ffmpeg', []).append(bundled)
            continue
        owner = run('dpkg', '-S', f'*/{name}').splitlines()[0].split(':', 2)
        package = owner[0] + ':' + owner[1].strip()
        groups.setdefault(package, []).append(bundled)
    for package, files in sorted(groups.items()):
        if package == 'ffmpeg':
            entry = pinned('ffmpeg', files)
            copy_licences(entry, pinned_licences('ffmpeg'), notices)
            entries.append(entry)
            continue
        version, source_name, source_version = run(
            'dpkg-query', '-W', '-f=${Version}\t${source:Package}\t${source:Version}', package).split('\t')
        licence, copyright_file = debian_licence(package)
        uris = run('apt-get', 'source', '--print-uris', '--only-source', f'{source_name}={source_version}')
        source = [{'url': url, digest.split(':', 1)[0].lower(): digest.split(':', 1)[1]}
                  for url, _, _, digest in re.findall(r"^'([^']+)' (\S+) (\d+) (\S+)", uris, re.M)]
        if not source:
            raise SystemExit(f'No source package found for {source_name} {source_version}; enable deb-src')
        # One source package can build several bundled libraries; keep one entry.
        entry = next((e for e in entries if (e['name'], e['version']) == (source_name, source_version)), None)
        if entry:
            entry['packages'].append(package)
            entry['files'] += files
        else:
            entry = {'name': source_name, 'version': source_version, 'packages': [package], 'licence': licence,
                     'origin': 'ubuntu', 'files': files, 'source': source}
            entries.append(entry)
        if copyright_file:
            copy_licences(entry, [copyright_file], notices)
    return entries


def windows(notices):
    checkout = CACHE / f'chiaki-py-windows-{MACHINE}'
    triplet = 'x64-windows-release'
    installed = checkout / f'build-orbit-play-windows-{MACHINE}' / 'vcpkg_installed' / triplet
    owners = {}
    for listing in (installed.parent / 'vcpkg/info').glob(f'*_{triplet}.list'):
        port = listing.name.split('_')[0]
        for line in listing.read_text().splitlines():
            owners[Path(line).name.lower()] = port
    groups, entries = {}, []
    for bundled in engine_libraries():
        name = original_name(bundled).lower()
        if FFMPEG.match(name):
            groups.setdefault('ffmpeg', []).append(bundled)
        elif name.startswith('libplacebo'):
            groups.setdefault('libplacebo', []).append(bundled)
        elif name.startswith(('msvcp', 'vcruntime', 'concrt')):
            groups.setdefault('msvc-runtime', []).append(bundled)
        elif name in owners:
            groups.setdefault(owners[name], []).append(bundled)
        else:
            raise SystemExit(f'Cannot tell which package provides {bundled}')
    # Ports linked statically into the engine or libplacebo also ship.
    ports = {listing.name.split('_')[0] for listing in (installed.parent / 'vcpkg/info').glob(f'*_{triplet}.list')}
    tools = {port for port in ports if port.startswith('vcpkg-') or port in ('pkgconf',)}
    for port in sorted(ports - tools - set(groups)):
        groups[port] = []
    cache = (checkout / f'build-orbit-play-windows-{MACHINE}' / 'CMakeCache.txt').read_text()
    for key, files in sorted(groups.items()):
        if key == 'ffmpeg':
            entry = pinned('ffmpeg', files)
            copy_licences(entry, pinned_licences('ffmpeg'), notices)
        elif key == 'libplacebo':
            tag = re.search(r'^CHIAKI_PY_LIBPLACEBO_TAG:STRING=(.+)$', cache, re.M).group(1)
            entry = {'name': 'libplacebo', 'version': tag.lstrip('v'), 'licence': 'LGPL-2.1-or-later',
                     'origin': 'engine-build', 'files': files,
                     'source': [{'repository': 'https://github.com/haasn/libplacebo', 'tag': tag}]}
            copy_licences(entry, [checkout / f'build-orbit-play-windows-{MACHINE}' / 'libplacebo-src'], notices)
        elif key == 'msvc-runtime':
            entry = {'name': 'msvc-runtime', 'version': 'Visual Studio 2022', 'origin': 'microsoft', 'files': files,
                     'licence': 'LicenseRef-Microsoft-Visual-C-Redistributable', 'source': []}
        else:
            spdx = json.loads((installed / 'share' / key / 'vcpkg.spdx.json').read_text())
            port = next(p for p in spdx['packages'] if p['name'] == key)
            downloads = []
            for package in spdx['packages']:
                location = str(package.get('downloadLocation', ''))
                checksums = {c['algorithm'].lower(): c['checksumValue'] for c in package.get('checksums') or []}
                github = re.fullmatch(r'git\+https://github\.com/([^@#]+)@(.+)', location)
                if location.startswith('http'):
                    downloads.append({'url': location, **checksums})
                elif github:
                    # vcpkg_from_github downloads GitHub's archive of that ref.
                    downloads.append({'url': f'https://github.com/{github[1]}/archive/{github[2]}.tar.gz', **checksums})
            licence = port.get('licenseConcluded')
            if not licence or licence == 'NOASSERTION' or licence.startswith('LicenseRef-vcpkg-null'):
                licence = VCPKG_LICENCES.get(key, 'NOASSERTION')
            entry = {'name': key, 'version': port['versionInfo'], 'licence': licence,
                     'origin': 'vcpkg', 'linkage': 'shared' if files else 'static', 'files': files,
                     'source': [*downloads, {'vcpkg_port': key, 'vcpkg': os.environ.get('VCPKG_TAG', '2026.07.29')}]}
            copy_licences(entry, [installed / 'share' / key / 'copyright'], notices)
        entries.append(entry)
    return entries


def python_packages():
    result = []
    for dist in sorted(metadata.distributions(), key=lambda d: d.metadata['Name'].lower()):
        licence = dist.metadata.get('License-Expression') or dist.metadata.get('License') or ''
        classifiers = [c.split(' :: ')[-1] for c in dist.metadata.get_all('Classifier') or [] if c.startswith('License ::')]
        result.append({'name': dist.metadata['Name'], 'version': dist.version,
                       'licence': licence.splitlines()[0][:120] if licence else '; '.join(classifiers) or 'NOASSERTION'})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--notices', type=Path, help='Copy licence files into this folder')
    args = parser.parse_args()
    if args.notices and args.notices.exists():
        shutil.rmtree(args.notices)
    native = {'Darwin': macos, 'Linux': linux, 'Windows': windows}[SYSTEM](args.notices)
    inventory = {'platform': TAG, 'engine': engine_entry(), 'native': native, 'python': python_packages()}
    lock = ROOT / 'locks' / f'native-{TAG}.json'
    lock.write_text(json.dumps(inventory, indent=2) + '\n')
    if args.notices:
        args.notices.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lock, args.notices / lock.name)
    files = sum(len(entry['files']) for entry in native)
    print(f'{lock.name}: {len(native)} native packages ({files} bundled files), {len(inventory["python"])} Python packages.')


if __name__ == '__main__':
    main()
