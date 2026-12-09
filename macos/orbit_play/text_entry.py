"""Text the PS5 asks for, typed on the computer's keyboard.

When the stream asks the console to hand over its text entry, the console sends
the current text whenever a text field opens. A box then opens over the video:
each edit replaces the console's text, and the console confirms each change in
turn. Enter finishes as Done would on the PS5, once the console has the last
change. Esc hands the text back to the PS5's own keyboard, which is what the
console does with a rejected entry: it keeps the text. While the box is open,
keys type into it instead of playing their actions.
"""
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QLabel, QLineEdit, QVBoxLayout, QWidget

from .i18n import tr
from .player_ui import CREAM, INK, MUTED, YELLOW, pixel_font

# The console's own limit for most fields; longer text is cut, not sent.
MAX_LENGTH = 512
# How long Enter waits for the console to confirm the last change before finishing anyway.
CONFIRM_MS = 1500


class TextEntry(QWidget):
    # The console's events arrive on the stream's threads; signals bring them to the window's.
    opened = pyqtSignal(str)
    changed = pyqtSignal(str)
    ended = pyqtSignal()

    def __init__(self, video, cp_session, on_close=None):
        super().__init__(video)
        self.video, self.cp_session = video, cp_session
        self.on_close = on_close or (lambda: None)
        title = QLabel(tr('TYPE ON THE PS5'))
        title.setStyleSheet(f'color: {YELLOW};')
        self.field = QLineEdit()
        self.field.setMaxLength(MAX_LENGTH)
        self.field.setStyleSheet(f'QLineEdit {{ background: {CREAM}; color: {INK}; border: none; padding: 8px 10px; }}')
        hint = QLabel(tr('Enter sends   Esc: PS5 keyboard'))
        hint.setStyleSheet(f'color: {MUTED};')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 14, 18, 16)
        layout.setSpacing(10)
        for widget in (title, self.field, hint):
            widget.setFont(pixel_font(18))
            layout.addWidget(widget)
        self.field.textEdited.connect(self.send)
        self.field.returnPressed.connect(self.accept)
        self.opened.connect(self.open)
        self.changed.connect(self.console_text)
        self.ended.connect(self.close_box)
        # Changes sent and not yet confirmed by the console, oldest first.
        self.sent = []
        self.finishing = False
        self.entry = 0  # counts openings, so a late timer never finishes a newer entry
        self.subscriptions = [
            cp_session.on_keyboard_opened().subscribe(self.opened.emit),
            cp_session.on_keyboard_text_changed().subscribe(self.changed.emit),
            cp_session.on_keyboard_closed().subscribe(lambda _: self.ended.emit()),
        ]
        self.hide()

    def open(self, text):
        self.sent, self.finishing = [], False
        self.entry += 1
        self.field.setReadOnly(False)
        self.field.setText(text[:MAX_LENGTH])
        self.place()
        self.show()
        self.raise_()
        self.field.setFocus(Qt.FocusReason.OtherFocusReason)
        self.field.selectAll()

    def place(self):
        width = max(320, min(720, self.video.width() * 3 // 5))
        self.setFixedWidth(min(width, self.video.width()))
        self.adjustSize()
        self.move((self.video.width() - self.width()) // 2, max(0, self.video.height() - self.height() - 48))

    def send(self, text):
        self.sent.append(text)
        self.cp_session.keyboard_set_text(text)

    def console_text(self, text):
        if text in self.sent:
            # The console confirms a change from here, and so every one sent before it.
            del self.sent[:self.sent.index(text) + 1]
        elif not self.sent and text != self.field.text():
            # The console changed the text itself, such as clearing it: show what it has. While
            # changes from here are on their way, it is an older text and would undo typing.
            self.field.setText(text[:MAX_LENGTH])
        if self.finishing and not self.sent:
            self.finish()

    def accept(self):
        # Finishing before the console has the last change would drop it.
        self.finishing = True
        self.field.setReadOnly(True)
        if self.sent:
            entry = self.entry
            QTimer.singleShot(CONFIRM_MS, lambda: self.finish() if entry == self.entry else None)
        else:
            self.finish()

    def finish(self):
        if not self.finishing:
            return
        self.finishing = False
        self.cp_session.keyboard_accept()
        self.close_later()

    def reject(self):
        self.cp_session.keyboard_reject()
        self.close_later()

    def close_later(self):
        # Once the key that finished is handled: closing at once would let it reach the video
        # and press its action on the PS5.
        QTimer.singleShot(0, self.close_box)

    def close_box(self):
        if self.isVisible():
            self.hide()
            self.on_close()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            return  # the field has sent the text; it goes no further
        super().keyPressEvent(event)

    def unsubscribe(self):
        for subscription in self.subscriptions:
            subscription.unsubscribe()
        self.subscriptions = []

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(INK))
        painter.fillRect(0, 0, 4, self.height(), QColor(YELLOW))
        painter.end()
