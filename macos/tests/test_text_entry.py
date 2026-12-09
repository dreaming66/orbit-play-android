import os
from pathlib import Path
import subprocess
import sys
import textwrap
import unittest


def run(script):
    return subprocess.run([sys.executable, '-c', textwrap.dedent(script)], cwd=Path(__file__).resolve().parent.parent,
                          env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'}, capture_output=True, text=True, timeout=15)


class TextEntryTests(unittest.TestCase):
    def test_text_the_ps5_asks_for_is_typed_sent_and_finished(self):
        result = run('''
            import threading
            from unittest.mock import Mock
            from orbit_play.runtime import configure_engine
            configure_engine()
            from PyQt6.QtCore import QEvent, Qt
            from PyQt6.QtGui import QKeyEvent
            from PyQt6.QtTest import QTest
            from PyQt6.QtWidgets import QApplication, QMainWindow, QWidget
            from orbit_play.inputs import PlayerInputs
            from orbit_play.text_entry import TextEntry

            class Source:
                def __init__(self): self.callbacks = []
                def subscribe(self, callback):
                    self.callbacks.append(callback)
                    return Mock()
                def fire(self, value):
                    # As the engine does: from one of the stream's own threads.
                    thread = threading.Thread(target=lambda: [c(value) for c in self.callbacks]); thread.start(); thread.join()

            app = QApplication([])
            window = QMainWindow(); video = QWidget(); window.setCentralWidget(video); window.resize(800, 450); window.show()
            native = Mock(); opened, changed, closed = Source(), Source(), Source()
            native.on_keyboard_opened.return_value = opened
            native.on_keyboard_text_changed.return_value = changed
            native.on_keyboard_closed.return_value = closed
            commands = []
            inputs = PlayerInputs(window, video, native, command=commands.append)
            returned = []
            entry = TextEntry(video, native, lambda: returned.append(True)); inputs.text_entry = entry
            video.setFocus(); app.processEvents()

            opened.fire('old'); app.processEvents()
            assert entry.isVisible() and entry.field.text() == 'old' and entry.field.hasSelectedText()
            QTest.keyClicks(entry.field, 'find me')  # replaces the selected text; N and B type, not toggle
            sent = [c.args[0] for c in native.keyboard_set_text.call_args_list]
            assert sent == ['f', 'fi', 'fin', 'find', 'find ', 'find m', 'find me'], sent
            assert commands == [] and not native.press_cross.called, commands
            # The console confirms changes later; an older one must not undo the typing.
            changed.fire('fin'); app.processEvents()
            assert entry.field.text() == 'find me'
            # Enter waits for the console to have the last change.
            QTest.keyClick(entry.field, Qt.Key.Key_Return); app.processEvents()
            native.keyboard_accept.assert_not_called()
            assert entry.isVisible() and entry.field.isReadOnly()
            changed.fire('find me'); app.processEvents(); app.processEvents()
            native.keyboard_accept.assert_called_once()
            assert native.keyboard_set_text.call_count == 7  # nothing sent twice
            assert not native.press_cross.called  # the Return that finished typing stays out of the game
            assert not entry.isVisible() and returned == [True]

            # With every change confirmed, the console's own change shows.
            opened.fire('x'); app.processEvents()
            assert not entry.field.isReadOnly()
            changed.fire('cleared by the PS5'); app.processEvents()
            assert entry.field.text() == 'cleared by the PS5'
            # Without a confirmation, Enter finishes after a moment anyway.
            QTest.keyClicks(entry.field, '!')
            QTest.keyClick(entry.field, Qt.Key.Key_Return)
            QTest.qWait(1700); app.processEvents()
            assert native.keyboard_accept.call_count == 2 and not entry.isVisible()

            # Esc hands the text to the PS5's own keyboard.
            opened.fire(''); app.processEvents()
            QTest.keyClick(entry.field, Qt.Key.Key_Escape); app.processEvents()
            native.keyboard_reject.assert_called_once()
            assert not entry.isVisible()

            opened.fire('x'); app.processEvents(); closed.fire(True); app.processEvents()
            assert not entry.isVisible()  # the console ended it itself
            assert native.keyboard_accept.call_count == 2; native.keyboard_reject.assert_called_once()

            # Closed again, keys play their actions.
            video.setFocus(); app.processEvents()
            app.sendEvent(video, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
            native.press_cross.assert_called_once()
            inputs.close(); entry.unsubscribe()
        ''')
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
