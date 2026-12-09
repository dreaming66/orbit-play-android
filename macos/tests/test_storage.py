import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from orbit_play.storage import EVENTS_LIMIT, Store, default_path


class IdentityStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name)
        self.patch = patch('orbit_play.storage.Path.home', return_value=self.home)
        self.patch.start()
        # Keep each platform's default folder inside the temporary home.
        self.environment = patch.dict(os.environ)
        self.environment.start()
        for name in ('APPDATA', 'XDG_CONFIG_HOME'):
            os.environ.pop(name, None)
        self.folder = default_path()

    def tearDown(self):
        self.environment.stop()
        self.patch.stop()
        self.temp.cleanup()

    def test_new_install_uses_orbit_play_directory(self):
        store = Store()
        self.assertTrue(store.path.is_relative_to(self.home))
        self.assertEqual(store.path, self.folder)
        if os.name == 'posix':
            self.assertEqual(store.path.stat().st_mode & 0o777, 0o700)

    def test_existing_pairing_is_loaded(self):
        current = self.folder
        current.mkdir(parents=True)
        pairing = {'registration': {'fixture': 'existing identity'}, 'settings': {'fps': 30}}
        (current / 'console.json').write_text(json.dumps(pairing))
        self.assertEqual(Store().load(), pairing)

    def test_symlinked_state_is_rejected_without_reading_pairings(self):
        self.folder.parent.mkdir(parents=True)
        target = self.home / 'other-user'
        target.mkdir()
        self.folder.symlink_to(target)
        with self.assertRaises(ValueError):
            Store()

    def test_default_folder_for_each_platform(self):
        self.assertEqual(default_path('darwin', {}), self.home / 'Library/Application Support/Orbit Play')
        self.assertEqual(default_path('win32', {'APPDATA': '/fixture/Roaming'}), Path('/fixture/Roaming/Orbit Play'))
        self.assertEqual(default_path('win32', {}), self.home / 'AppData/Roaming/Orbit Play')
        self.assertEqual(default_path('linux', {'XDG_CONFIG_HOME': '/fixture/config'}), Path('/fixture/config/orbit-play'))
        for value in ({}, {'XDG_CONFIG_HOME': ''}, {'XDG_CONFIG_HOME': 'relative'}):
            self.assertEqual(default_path('linux', value), self.home / '.config/orbit-play')



class EventLogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'state')
        self.log, self.older = self.store.path / 'events.log', self.store.path / 'events.log.1'

    def test_events_are_read_back_in_order_by_another_store(self):
        self.assertEqual(self.store.load_events(), [])
        for number in range(3):
            self.store.append_event({'time': number, 'operation': 'play', 'result': 'ok'})
        self.assertEqual([event['time'] for event in Store(self.store.path).load_events()], [0, 1, 2])
        self.assertEqual(len(self.log.read_text().splitlines()), 3)
        if os.name == 'posix':
            self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)

    def test_the_log_keeps_one_older_file_and_stays_small(self):
        event = {'time': 1800000000, 'operation': 'play', 'result': 'failed', 'code': 'connect_timeout'}
        for number in range(4000):
            self.store.append_event(dict(event, native_code=number))
        self.assertTrue(self.older.is_file())
        self.assertLessEqual(self.log.stat().st_size, EVENTS_LIMIT + 200)
        self.assertLessEqual(self.older.stat().st_size, EVENTS_LIMIT + 200)
        self.assertEqual(sorted(path.name for path in self.store.path.iterdir()), ['events.log', 'events.log.1'])
        numbers = [item['native_code'] for item in self.store.load_events()]
        self.assertEqual(numbers[-1], 3999)
        self.assertEqual(numbers, list(range(numbers[0], 4000)))
        self.assertGreater(len(numbers), 400)

    def test_lines_that_are_not_events_are_left_out(self):
        self.log.write_bytes(b'{"time":1}\nnot json\n[1,2]\n"text"\n\xff\xfe\n\n{"time":2}\n{"time":3')
        self.assertEqual(self.store.load_events(), [{'time': 1}, {'time': 2}])

    def test_an_event_that_cannot_be_saved_is_dropped_quietly(self):
        self.store.append_event({'time': object()})
        self.assertFalse(self.log.exists())
        self.log.mkdir()
        self.store.append_event({'time': 1})
        self.assertEqual(self.store.load_events(), [])

    @unittest.skipUnless(hasattr(os, 'symlink') and os.name == 'posix', 'needs symbolic links')
    def test_a_linked_log_is_never_written_or_read(self):
        outside = Path(self.temp.name) / 'outside.txt'
        outside.write_text('{"time":7,"operation":"private","result":"private"}\n')
        for path in (self.log, self.older):
            path.symlink_to(outside)
        self.store.append_event({'time': 1, 'operation': 'play', 'result': 'ok'})
        self.assertEqual(outside.read_text(), '{"time":7,"operation":"private","result":"private"}\n')
        self.assertEqual(self.store.load_events(), [])
