"""Install a newer Orbit Play release over this copy, then start it.

Only a release build updates itself, and only where it can replace its own
files: the app bundle on a Mac, the extracted folder on Windows, the AppImage on
Linux. The new package comes from the release on GitHub over HTTPS and must
match the size and SHA-256 that the release's own release.json lists for it.
The swap happens after this copy exits; if it fails, the old copy is put back.
Saved pairings and settings live elsewhere and are kept.
"""
import hashlib
import json
import os
from pathlib import Path
import platform as platform_module
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

from . import __version__, updates
from .helper import FlowError
from .i18n import N_, tr

DOWNLOAD = 'https://github.com/{repository}/releases/download/v{version}/{name}'
SUFFIXES = {'macos': '.dmg', 'windows': '.zip', 'linux': '.AppImage'}
# The largest package so far is about 250 MB.
MAX_BYTES = 1024 * 1024 * 1024
CHUNK = 1024 * 1024
NOT_HERE = N_('This copy of Orbit Play can’t update itself. Choose See what’s new to download the new version.')


def package_tag(system=None, machine=None):
    """The release's name for this computer, such as 'macos-arm64', or None."""
    system = system or sys.platform
    machine = (machine or platform_module.machine()).lower()
    if system == 'darwin' and machine == 'arm64':
        return 'macos-arm64'
    if system == 'win32':
        return 'windows-x64'  # Windows on ARM runs the x64 build
    if system.startswith('linux'):
        return {'x86_64': 'linux-x64', 'amd64': 'linux-x64', 'aarch64': 'linux-arm64', 'arm64': 'linux-arm64'}.get(machine)
    return None


def package_name(version, tag):
    return f'OrbitPlay-{version}-{tag}{SUFFIXES[tag.split("-")[0]]}'


def install_target(frozen=None, executable=None, system=None, environ=None):
    """What this copy replaces: the .app, the app folder or the AppImage. None when it can't."""
    frozen = getattr(sys, 'frozen', False) if frozen is None else frozen
    executable = Path(executable or sys.executable)
    system = system or sys.platform
    environ = os.environ if environ is None else environ
    if not frozen:
        return None
    if system == 'darwin':
        target = executable.parents[2] if len(executable.parents) > 2 else None
        # A Mac app opened from Downloads may run from a read-only translocated copy.
        if target is None or target.suffix != '.app' or 'AppTranslocation' in target.parts:
            return None
    elif system == 'win32':
        target = executable.parent
        if executable.name.lower() != 'orbitplay.exe':
            return None
    elif system.startswith('linux'):
        image = environ.get('APPIMAGE')
        target = Path(image) if image else None
        if target is None or not target.is_file():
            return None
    else:
        return None
    return target if os.access(target.parent, os.W_OK) else None


def open_url(url, timeout=30):
    request = urllib.request.Request(url, headers={'User-Agent': f'Orbit-Play/{__version__}'})
    return urllib.request.urlopen(request, timeout=timeout)


def release_entry(version, name, opener=open_url):
    """The size and SHA-256 that release.json of `version` lists for the file `name`."""
    url = DOWNLOAD.format(repository=updates.REPOSITORY, version=version, name='release.json')
    try:
        with opener(url) as response:
            raw = response.read(64 * 1024 + 1)
        if len(raw) > 64 * 1024:
            raise ValueError('release.json is too large')
        data = json.loads(raw)
    except (OSError, ValueError):
        raise FlowError('update_failed', tr('Orbit Play could not read the new release. Check your internet '
                        'connection, then try again.')) from None
    entries = data.get('artifacts') if isinstance(data, dict) and data.get('version') == version else None
    entry = next((item for item in entries or [] if isinstance(item, dict) and item.get('file') == name), None)
    if (entry is None or type(entry.get('bytes')) is not int or not 0 < entry['bytes'] <= MAX_BYTES
            or not isinstance(entry.get('sha256'), str) or not re.fullmatch(r'[0-9a-f]{64}', entry['sha256'])):
        raise FlowError('update_failed', tr('The new release has no package for this computer yet. Choose See '
                        'what’s new to download it.'))
    return entry['bytes'], entry['sha256']


def download(version, name, size, sha256, folder, progress=lambda done, total: None,
             cancelled=lambda: False, opener=open_url):
    """The verified package in `folder`; a partial or wrong download is removed."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < size * 3:
        raise FlowError('update_failed', tr('There isn’t enough free space to update Orbit Play.'))
    path, partial = folder / name, folder / (name + '.part')
    url = DOWNLOAD.format(repository=updates.REPOSITORY, version=version, name=name)
    digest, done = hashlib.sha256(), 0
    try:
        with opener(url, timeout=60) as response, open(partial, 'wb') as output:
            while chunk := response.read(CHUNK):
                if cancelled():
                    raise FlowError('cancelled', tr('Update stopped.'))
                done += len(chunk)
                if done > size:
                    break
                digest.update(chunk)
                output.write(chunk)
                progress(done, size)
    except OSError:
        partial.unlink(missing_ok=True)
        raise FlowError('update_failed', tr('The download stopped. Check your internet connection, then try again.')) from None
    except FlowError:
        partial.unlink(missing_ok=True)
        raise
    if done != size or digest.hexdigest() != sha256:
        partial.unlink(missing_ok=True)
        raise FlowError('update_failed', tr('The download didn’t match the release, so it wasn’t installed. Try again.'))
    os.replace(partial, path)
    return path


def run(command, **options):
    return subprocess.run(command, check=True, capture_output=True, timeout=600, **options)


def stage_macos(package, target, version):
    """Copy the new app out of its disk image to a hidden folder beside this one."""
    staged = target.parent / f'.{target.name}.update'
    shutil.rmtree(staged, ignore_errors=True)
    with tempfile.TemporaryDirectory() as mount:
        run(['hdiutil', 'attach', '-nobrowse', '-readonly', '-noautoopen', '-mountpoint', mount, str(package)])
        try:
            source = Path(mount) / 'Orbit Play.app'
            if not source.is_dir():
                raise FlowError('update_failed', tr('The new disk image has no Orbit Play app.'))
            run(['ditto', str(source), str(staged)])
        finally:
            subprocess.run(['hdiutil', 'detach', mount, '-force'], capture_output=True, timeout=120)
    try:
        run(['codesign', '--verify', '--deep', '--strict', str(staged)])
        info = plistlib.loads((staged / 'Contents/Info.plist').read_bytes())
        # The bundle carries the version without a pre-release suffix.
        if info.get('CFBundleShortVersionString') != version.split('-')[0]:
            raise ValueError(info.get('CFBundleShortVersionString'))
    except (subprocess.SubprocessError, OSError, ValueError):
        shutil.rmtree(staged, ignore_errors=True)
        raise FlowError('update_failed', tr('The new app didn’t pass its check, so it wasn’t installed.')) from None
    return staged


def stage_windows(package, target):
    """Unpack the new app folder beside this one, refusing any path that leaves it."""
    staging = target.parent / f'.{target.name}.update'
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    root = staging.resolve()
    with zipfile.ZipFile(package) as archive:
        for member in archive.infolist():
            destination = (staging / member.filename).resolve()
            if root not in destination.parents and destination != root:
                shutil.rmtree(staging, ignore_errors=True)
                raise FlowError('update_failed', tr('The new package has an unsafe file path, so it wasn’t installed.'))
        archive.extractall(staging)
    folder = staging / 'Orbit Play'
    if not (folder / 'OrbitPlay.exe').is_file():
        shutil.rmtree(staging, ignore_errors=True)
        raise FlowError('update_failed', tr('The new package has no Orbit Play app.'))
    return folder


def stage_linux(package, target):
    staged = target.parent / f'.{target.name}.update'
    shutil.copyfile(package, staged)
    staged.chmod(0o755)
    return staged


MAC_SWAP = '''#!/bin/sh
# Waits for Orbit Play to quit, puts the new app in its place and opens it.
while kill -0 "$1" 2>/dev/null; do sleep 0.2; done
if mv "$2" "$4"; then
  if mv "$3" "$2"; then rm -rf "$4"; else mv "$4" "$2"; fi
fi
rm -f "$0"
open "$2"
'''

# The setup program's ID (packaging/windows/orbit-play.iss), under which Windows lists the install.
WINDOWS_SETUP_ID = '{8E6C1F0B-5C0F-4B3A-9E07-0E3B6A0C5D21}'
WINDOWS_SWAP = r'''param([int]$Id, [string]$Target, [string]$Staged, [string]$Old, [string]$Staging, [string]$Version)
# Waits for Orbit Play to quit, puts the new folder in its place and starts it.
Wait-Process -Id $Id -Timeout 120 -ErrorAction SilentlyContinue
for ($try = 0; $try -lt 40; $try++) {
  try { Rename-Item -LiteralPath $Target -NewName (Split-Path $Old -Leaf) -ErrorAction Stop; break }
  catch { Start-Sleep -Milliseconds 500 }
}
if (Test-Path -LiteralPath $Old) {
  try {
    Move-Item -LiteralPath $Staged -Destination $Target -ErrorAction Stop
    Remove-Item -LiteralPath $Old -Recurse -Force -ErrorAction SilentlyContinue
    # A copy installed by the setup program: Windows' list of apps shows the new version.
    $Installed = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\SETUP_ID_is1'
    if ($Version -and (Test-Path -LiteralPath $Installed)) {
      Set-ItemProperty -LiteralPath $Installed -Name DisplayVersion -Value $Version -ErrorAction SilentlyContinue
      Set-ItemProperty -LiteralPath $Installed -Name DisplayName -Value 'Orbit Play' -ErrorAction SilentlyContinue
    }
  } catch { Rename-Item -LiteralPath $Old -NewName (Split-Path $Target -Leaf) }
}
Remove-Item -LiteralPath $Staging -Recurse -Force -ErrorAction SilentlyContinue
Start-Process -FilePath (Join-Path $Target 'OrbitPlay.exe')
Remove-Item -LiteralPath $PSCommandPath -Force -ErrorAction SilentlyContinue
'''.replace('SETUP_ID', WINDOWS_SETUP_ID)

LINUX_RESTART = '''#!/bin/sh
# Waits for Orbit Play to quit, then starts the new AppImage at the same path.
while kill -0 "$1" 2>/dev/null; do sleep 0.2; done
rm -f "$0"
exec "$2"
'''


def detached():
    if sys.platform == 'win32':
        # Without a console at all (DETACHED_PROCESS), PowerShell exits before running its script.
        return {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
    return {'start_new_session': True}


def finish(staged, target, folder, system=None, pid=None, version=''):
    """Start the step that swaps in `staged` once this process exits. The caller then quits."""
    system = system or sys.platform
    pid = str(pid or os.getpid())
    folder = Path(folder)
    old = target.parent / f'.{target.name}.old'
    clean = {key: value for key, value in os.environ.items() if not key.startswith(('_MEI', '_PYI', 'PYINSTALLER', 'QT_'))}
    if system == 'darwin':
        script = folder / 'swap.sh'
        script.write_text(MAC_SWAP)
        command = ['/bin/sh', str(script), pid, str(target), str(staged), str(old)]
    elif system == 'win32':
        script = folder / 'swap.ps1'
        script.write_text(WINDOWS_SWAP)
        command = ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                   str(script), pid, str(target), str(staged), str(old), str(staged.parent), version]
    else:
        # The running AppImage keeps its own copy open; the new file takes its name now.
        os.replace(staged, target)
        script = folder / 'restart.sh'
        script.write_text(LINUX_RESTART)
        command = ['/bin/sh', str(script), pid, str(target)]
    # It outlives this process on purpose; kept here so it is never reported as left running.
    STARTED.append(subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, env=clean, close_fds=True, **detached()))


STARTED = []
