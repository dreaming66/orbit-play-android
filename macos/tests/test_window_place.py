import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from orbit_play import window_place


class WindowPlaceTests(unittest.TestCase):
    def test_the_place_is_kept_for_the_next_stream(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(window_place.load(folder))
            window_place.save(folder, 40, 60, 1280, 720, False)
            self.assertEqual(window_place.load(folder), (40, 60, 1280, 720, False))
            window_place.save(folder, -1600, 0, 1600, 900, True)
            self.assertEqual(window_place.load(folder), (-1600, 0, 1600, 900, True))
            if os.name != 'nt':  # Windows has no owner-only file modes
                self.assertEqual(os.stat(Path(folder) / window_place.FILE).st_mode & 0o777, 0o600)
            self.assertEqual([p.name for p in Path(folder).iterdir()], [window_place.FILE])  # no temporary file left

    def test_a_damaged_or_tiny_place_is_not_used(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / window_place.FILE
            for text in ('not json', '[]', '{"x": 1}', json.dumps({'x': 0, 'y': 0, 'width': 'wide', 'height': 9}),
                         json.dumps({'x': 0, 'y': 0, 'width': 100, 'height': 100})):
                path.write_text(text)
                self.assertIsNone(window_place.load(folder), text)
            window_place.save(folder, 0, 0, 200, 100, False)  # too small to keep
            self.assertEqual(path.read_text(), json.dumps({'x': 0, 'y': 0, 'width': 100, 'height': 100}))
        self.assertIsNone(window_place.load(None))
        window_place.save(None, 0, 0, 800, 600, False)  # no folder: nothing kept, no error

    def test_a_window_must_be_reachable_on_a_screen(self):
        screens = [(0, 25, 1440, 875), (1440, 0, 1920, 1080)]
        self.assertTrue(window_place.reachable(100, 100, 1280, screens))
        self.assertTrue(window_place.reachable(2000, 50, 800, screens))  # on the second screen
        self.assertTrue(window_place.reachable(-1100, 40, 1300, screens))  # partly off the left edge, 200 px of its top on screen
        self.assertFalse(window_place.reachable(-1200, 40, 1300, screens))  # only 100 px: too little to grab
        self.assertFalse(window_place.reachable(-3000, 100, 1280, screens))  # a screen that was unplugged
        self.assertFalse(window_place.reachable(100, 890, 1280, screens))  # title bar below the first screen
        self.assertFalse(window_place.reachable(100, 100, 1280, []))


class PlayerWindowTests(unittest.TestCase):
    def test_the_player_opens_where_it_was_left_and_can_open_in_full_screen(self):
        script = textwrap.dedent('''
            import json, sys, tempfile
            from pathlib import Path
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QObject, QRect, QTimer
            from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget
            from orbit_play.display import Display
            from orbit_play import window_place
            app = QApplication([])
            folder = tempfile.mkdtemp()
            def player():
                window = QMainWindow(); window.video = QWidget(); window.setCentralWidget(window.video)
                window.setGeometry(300, 200, 1920, 1080); window.show(); app.processEvents()
                display = Display.__new__(Display); QObject.__init__(display)
                display.window = window; display.was_maximized = False; display.state_dir = folder
                display.place_timer = QTimer(display); display.place_timer.setSingleShot(True)
                display.place_timer.timeout.connect(display.note_place)
                display.restore_place(); window.installEventFilter(display); app.processEvents()
                return display, window
            area = QApplication.primaryScreen().availableGeometry()
            # Nothing saved yet: the engine's own size and place stay.
            display, window = player()
            assert window.geometry() == QRect(300, 200, 1920, 1080), window.geometry()
            window.setGeometry(area.x() + 30, area.y() + 40, 960, 540); app.processEvents()
            display.note_place()
            display.toggle_fullscreen(); app.processEvents()
            assert window.isFullScreen()
            display.save_place()  # a stream ended in full screen: the normal place is kept
            saved = json.loads((Path(folder) / window_place.FILE).read_text())
            assert saved == {'x': area.x() + 30, 'y': area.y() + 40, 'width': 960, 'height': 540, 'maximized': False}, saved
            window.close()
            # The next stream opens there.
            display, window = player()
            assert window.geometry() == QRect(area.x() + 30, area.y() + 40, 960, 540), window.geometry()
            # A place on a screen that is gone is not used.
            window_place.save(folder, area.x() - 9000, 0, 960, 540, False)
            display, window = player()
            assert window.geometry() == QRect(300, 200, 1920, 1080), window.geometry()
            # The mini player keeps the normal place too.
            display.notice = Mock(); display.remote = None
            window.setGeometry(area.x() + 50, area.y() + 60, 1024, 576); app.processEvents(); display.note_place()
            display.toggle_mini(); app.processEvents()
            display.save_place()
            assert window_place.load(folder) == (area.x() + 50, area.y() + 60, 1024, 576, False), window_place.load(folder)
        ''')
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parent.parent,
                                env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
