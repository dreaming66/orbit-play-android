"""Packaging steps must not change the source a build is recorded against."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from orbit_play import updater

ROOT = Path(__file__).resolve().parent.parent
REPOSITORY = ROOT.parent


class PackagingTests(unittest.TestCase):
    def test_icon_step_leaves_the_macos_tree_unchanged(self):
        before = [(p.relative_to(ROOT).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest())
                  for p in sorted(ROOT.rglob('*')) if p.is_file() and '__pycache__' not in p.parts]
        with tempfile.TemporaryDirectory() as build:
            subprocess.run([sys.executable, str(ROOT / 'tools/build-icon.py')], check=True, capture_output=True,
                           env={**os.environ, 'ORBIT_PLAY_BUILD': build, 'QT_QPA_PLATFORM': 'offscreen'})
            self.assertTrue((Path(build) / 'OrbitPlay.ico').is_file())
        after = [(p.relative_to(ROOT).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest())
                 for p in sorted(ROOT.rglob('*')) if p.is_file() and '__pycache__' not in p.parts]
        self.assertEqual(after, before)

    def test_every_mac_build_step_targets_the_same_oldest_macos(self):
        minimum = runpy.run_path(str(ROOT / 'tools/build-deps.py'))['MACOS_MINIMUM']
        self.assertEqual(minimum, '15.0')
        spec = (ROOT / 'packaging/orbit-play.spec').read_text()
        self.assertIn(f'"LSMinimumSystemVersion": "{minimum}"', spec)
        self.assertIn(f"MACOS_MINIMUM = '{minimum}'", (ROOT / 'tools/setup-engine.py').read_text())
        link_build = REPOSITORY / 'native-link/tools/build-nodes.sh'
        if link_build.is_file():
            self.assertIn(f'MACOSX_DEPLOYMENT_TARGET={minimum} cargo build', link_build.read_text())
        for path in ('tools/build-deps.py', 'tools/setup-engine.py', 'packaging/orbit-play.spec'):
            self.assertNotRegex((ROOT / path).read_text(), r"(?<![\d.])26\.0", path)


class MacCompatibilityTests(unittest.TestCase):
    """tools/macos-compat.py reads an SDK's .tbd stubs: what each system library exports."""

    def setUp(self):
        self.tool = runpy.run_path(str(ROOT / 'tools/macos-compat.py'))

    def write_sdk(self, root):
        lib = Path(root) / 'usr/lib'
        lib.mkdir(parents=True)
        (lib / 'libexpat.1.tbd').write_text(textwrap.dedent('''\
            --- !tapi-tbd
            tbd-version:     4
            targets:         [ x86_64-macos, arm64-macos ]
            install-name:    '/usr/lib/libexpat.1.dylib'
            exports:
              - targets:         [ x86_64-macos, arm64-macos ]
                symbols:         [ _XML_ParserCreate, _XML_SetBillionLaughsAttackProtectionActivationThreshold,
                                   _XML_StopParser ]
              - targets:         [ x86_64-macos ]
                symbols:         [ _XML_IntelOnly ]
            ...
            '''))
        (lib / 'libSystem.B.tbd').write_text(textwrap.dedent('''\
            --- !tapi-tbd
            tbd-version:     4
            targets:         [ arm64-macos ]
            install-name:    '/usr/lib/libSystem.B.dylib'
            reexported-libraries:
              - targets:         [ arm64-macos ]
                libraries:       [ '/usr/lib/system/libsystem_c.dylib' ]
            exports:
              - targets:         [ arm64-macos ]
                symbols:         [ _mach_task_self_ ]
                objc-classes:    [ NSThing ]
            ...
            --- !tapi-tbd
            tbd-version:     4
            targets:         [ arm64-macos ]
            install-name:    '/usr/lib/system/libsystem_c.dylib'
            exports:
              - targets:         [ arm64-macos ]
                symbols:         [ _malloc, _free ]
            ...
            '''))

    def test_a_function_missing_from_the_older_macos_is_found(self):
        with tempfile.TemporaryDirectory() as root:
            self.write_sdk(root)
            sdk = self.tool['SDK'](root)
            expat = sdk.exports('/usr/lib/libexpat.1.dylib')
            self.assertIn('_XML_StopParser', expat)
            self.assertNotIn('_XML_SetAllocTrackerActivationThreshold', expat)  # new in macOS 26's expat
            self.assertNotIn('_XML_IntelOnly', expat)  # another processor's
            system = sdk.exports('/usr/lib/libSystem.B.dylib')
            # Re-exported libraries count, and a class brings its metaclass.
            self.assertTrue({'_malloc', '_free', '_mach_task_self_', '_OBJC_CLASS_$_NSThing',
                             '_OBJC_METACLASS_$_NSThing'} <= system)
            self.assertIsNone(sdk.exports('/usr/lib/libnewer.dylib'))

    def test_imports_name_their_library_without_its_version(self):
        names = self.tool['short_names']
        self.assertIn('libexpat', names('/usr/lib/libexpat.1.dylib'))
        self.assertIn('libSystem', names('/usr/lib/libSystem.B.dylib'))
        self.assertIn('libc++', names('/usr/lib/libc++.1.dylib'))
        self.assertIn('AppKit', names('/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit'))
        self.assertIn('libavutil.60.26.103', names('@rpath/libavutil.60.26.103.dylib'))


class WindowsSetupTests(unittest.TestCase):
    """The setup program installs the same app folder as the zip, where its self-update still works."""

    def setUp(self):
        self.recipe = (ROOT / 'packaging/windows/orbit-play.iss').read_text(encoding='utf-8')

    def test_it_installs_for_one_user_where_the_app_can_replace_itself(self):
        self.assertIn('PrivilegesRequired=lowest', self.recipe)
        self.assertIn('DefaultDirName={localappdata}\\Programs\\Orbit Play', self.recipe)
        # The app sits in its own folder, named as the zip names it, beside the uninstaller: the
        # self-update swaps that folder whole and must find OrbitPlay.exe in it.
        self.assertIn('DestDir: "{app}\\Orbit Play"', self.recipe)
        self.assertEqual(len(re.findall(r'Filename: "\{app\}\\Orbit Play\\OrbitPlay\.exe"', self.recipe)), 3)
        target = Path('C:/Users/someone/AppData/Local/Programs/Orbit Play/Orbit Play')
        self.assertEqual(updater.install_target(True, target / 'OrbitPlay.exe', 'win32', {}) is None,
                         not os.access(target.parent, os.W_OK))
        # What an update leaves beside the app while it runs is cleaned up with it.
        for left in ('.Orbit Play.update', '.Orbit Play.old'):
            self.assertIn(f'Name: "{{app}}\\{left}"', self.recipe)
        self.assertEqual(f'.{target.name}.update', '.Orbit Play.update')
        # Start menu entry, uninstaller entry, and a clean app folder over a copy that updated itself.
        self.assertIn('Name: "{autoprograms}\\Orbit Play"', self.recipe)
        self.assertIn('UninstallDisplayName=Orbit Play', self.recipe)
        self.assertIn('[InstallDelete]', self.recipe)

    def test_a_self_update_keeps_windows_list_of_apps_right(self):
        self.assertIn('AppId={' + updater.WINDOWS_SETUP_ID, self.recipe)
        key = 'Uninstall\\' + updater.WINDOWS_SETUP_ID + '_is1'
        self.assertIn(key, updater.WINDOWS_SWAP)
        self.assertIn('Set-ItemProperty -LiteralPath $Installed -Name DisplayVersion -Value $Version', updater.WINDOWS_SWAP)
        with tempfile.TemporaryDirectory() as folder, patch('orbit_play.updater.subprocess.Popen') as started:
            folder = Path(folder)
            target, staged = folder / 'Orbit Play', folder / '.Orbit Play.update' / 'Orbit Play'
            updater.finish(staged, target, folder, 'win32', 4242, version='0.9.0')
            command = started.call_args.args[0]
            self.assertEqual(command[0], 'powershell.exe')
            self.assertEqual(command[-6:], ['4242', str(target), str(staged), str(folder / '.Orbit Play.old'),
                                            str(staged.parent), '0.9.0'])
            self.assertEqual((folder / 'swap.ps1').read_text(), updater.WINDOWS_SWAP)

    def test_the_compiler_is_found_where_its_installer_puts_it(self):
        find = runpy.run_path(str(ROOT / 'tools/package.py'))['inno_setup']
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertIsNone(find({'ProgramFiles(x86)': str(folder), 'LOCALAPPDATA': str(folder)}) if not __import__('shutil').which('ISCC') else None)
            chosen = folder / 'tools/ISCC.exe'
            chosen.parent.mkdir()
            chosen.write_bytes(b'')
            self.assertEqual(find({'ISCC': str(chosen)}), chosen)
            usual = folder / 'Inno Setup 6/ISCC.exe'
            usual.parent.mkdir()
            usual.write_bytes(b'')
            self.assertEqual(find({'ProgramFiles(x86)': str(folder)}), usual)
            self.assertEqual(find({'LOCALAPPDATA': str(folder / 'missing'), 'ProgramFiles': str(folder)}), usual)

    @unittest.skipUnless((REPOSITORY / 'tools/release.py').is_file(), 'requires monorepo tools/release.py')
    def test_a_release_carries_the_zip_and_the_setup_program(self):
        builds = runpy.run_path(str(REPOSITORY / 'tools/release.py'))['platform_builds']
        digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dist, helper = root / 'dist', root / 'orbit-play.elf'
            windows = dist / 'windows-x64'
            windows.mkdir(parents=True)
            helper.write_bytes(b'helper')
            node = root / 'link/dist/node/windows-x64/orbit-link-node.exe'
            node.parent.mkdir(parents=True)
            node.write_bytes(b'node')
            inventory = windows / 'native-windows-x64.json'
            inventory.write_text('{}')
            for name in ('OrbitPlay-0.8.0-windows-x64.zip', 'OrbitPlay-0.8.0-windows-x64-setup.exe'):
                (windows / name).write_bytes(name.encode())
                (windows / (name + '.build.json')).write_text(json.dumps({
                    'version': '0.8.0', 'platform': 'windows-x64', 'file': name, 'sha256': digest(windows / name),
                    'helper_sha256': digest(helper), 'node_sha256': digest(node), 'inventory_sha256': digest(inventory),
                    'source_sha256': 'source'}))
            found = builds(dist, '0.8.0', helper, 'source')
            # The zip stays the one the app's self-update downloads, whichever record is read first.
            self.assertEqual(found['windows-x64']['installer'].name, 'OrbitPlay-0.8.0-windows-x64.zip')
            self.assertEqual([path.name for path in found['windows-x64']['also']], ['OrbitPlay-0.8.0-windows-x64-setup.exe'])
            self.assertEqual(updater.package_name('0.8.0', 'windows-x64'), 'OrbitPlay-0.8.0-windows-x64.zip')
            # A setup program built from other source is refused like any other build.
            record = windows / 'OrbitPlay-0.8.0-windows-x64-setup.exe.build.json'
            record.write_text(record.read_text().replace('"source"', '"other"'))
            with self.assertRaises(ValueError):
                builds(dist, '0.8.0', helper, 'source')
