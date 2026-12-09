"""Install the pinned SDL3 build for controllers; run during setup, never while connecting to a console.

PySDL3 would download the newest SDL3 build for the computer's processor. This
installs the pinned release for the Python interpreter's architecture instead:
an x64 Python on Windows on ARM needs the x64 build. Files are checked against
locks/controller-<platform>.json; the first setup on a new platform records it.
"""
import hashlib
import io
from importlib.util import find_spec
import json
from pathlib import Path
import platform
import sysconfig
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
VERSION, TARGET = 'v3.4.16', 'v0.9.12b1'
SYSTEM = platform.system()
_MACHINE = sysconfig.get_platform().rsplit('-', 1)[-1] if SYSTEM == 'Windows' else platform.machine()
ARCH = 'ARM64' if _MACHINE.lower() in ('arm64', 'aarch64') else 'AMD64'
TAG = {'Darwin': 'macos', 'Linux': 'linux', 'Windows': 'windows'}[SYSTEM] + ('-arm64' if ARCH == 'ARM64' else '-x64')


def main():
    url = f'https://github.com/Aermoss/PySDL3-Build/releases/download/{VERSION}/{SYSTEM}-{ARCH}-{VERSION}.zip'
    with urllib.request.urlopen(url, timeout=120) as response:
        archive = zipfile.ZipFile(io.BytesIO(response.read()))
    files = {name: hashlib.sha256(archive.read(name)).hexdigest()
             for name in archive.namelist() if not name.endswith('/')}
    lock_path = ROOT / 'locks' / f'controller-{TAG}.json'
    record = {'version': VERSION, 'url': url, 'target': TARGET, 'arch': ARCH, 'system': SYSTEM, 'files': files}
    if lock_path.exists():
        lock = json.loads(lock_path.read_text())
        if (lock['url'], lock['files']) != (url, files):
            raise SystemExit(f'SDL3 build differs from {lock_path.name}; inspect it before updating the lock.')
    else:
        lock_path.write_text(json.dumps(record, indent=2) + '\n')
        print(f'Recorded {lock_path.name}; keep it with the source.')
    # find_spec locates PySDL3 without importing it, so nothing is downloaded here.
    target = Path(find_spec('sdl3').origin).parent / 'bin'
    target.mkdir(exist_ok=True)
    for old in target.iterdir():
        if old.is_file():
            old.unlink()
    archive.extractall(target)
    metadata = dict(record, files=[f'./{name}' for name in files], repair=False, find=False)
    (target / 'metadata.json').write_text(json.dumps(metadata, indent=4))
    print(f'SDL3 {VERSION} for {SYSTEM} {ARCH} installed. Playback disables downloads and update checks.')


if __name__ == '__main__':
    main()
