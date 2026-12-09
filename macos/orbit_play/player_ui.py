"""Bit Press surfaces shared by the native player and its controls guide."""
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (QDialog, QGridLayout, QHBoxLayout, QLabel,
                            QPushButton, QVBoxLayout, QWidget)

from .controls import default_keymap, label
from .i18n import tr
from .runtime import ROOT

INK = '#352334'
CREAM = '#f4ebd4'
YELLOW = '#f0ef64'
MUTED = '#d1becd'
_font_family = None


def pixel_font(size, bold=False):
    global _font_family
    if _font_family is None:
        font_id = QFontDatabase.addApplicationFont(str(ROOT / 'web/fonts/PixelifySans.ttf'))
        families = QFontDatabase.applicationFontFamilies(font_id)
        _font_family = families[0] if families else 'monospace'
    font = QFont(_font_family)
    font.setPixelSize(size)
    font.setBold(bold)
    return font


def logo(size, parent=None):
    label = QLabel(parent)
    label.setPixmap(QPixmap(str(ROOT / 'web/brand/orbit-mark.png')).scaled(
        size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
    label.setFixedSize(size, size)
    return label


BUTTON_STYLE = f'''
    QPushButton {{ color: {CREAM}; background: transparent; border: 1px solid #776275;
        padding: 8px 14px; }}
    QPushButton:hover, QPushButton:checked {{ color: {YELLOW}; border-color: {YELLOW}; }}
    QPushButton:focus {{ border: 1px solid {CREAM}; background: #241923; }}
    QPushButton#resume {{ background: {YELLOW}; color: {INK}; border: 2px solid {YELLOW}; }}
    QPushButton#resume:focus {{ border: 2px solid {CREAM}; }}
    QPushButton#resume:hover {{ background: {CREAM}; }}
'''


def keys_for(keymap, *actions, joiner=' / '):
    """How the guide writes an action's keys, or the first key of each of several actions."""
    if len(actions) == 1:
        return ' / '.join(label(key) for key in keymap.get(actions[0], [])) or '—'
    return joiner.join(label(keymap[action][0]) if keymap.get(action) else '—' for action in actions)


def fullscreen_keys(keymap, platform=None):
    """How the player names its full screen shortcut (see PlayerInputs.fullscreen_key)."""
    if (platform or sys.platform) == 'darwin':
        return '⌃⌘F'
    return 'Alt+Enter' if any('F11' in keys for keys in keymap.values()) else 'F11'


def guide_groups(keymap, mouse_aim=False):
    sticks = lambda name: keys_for(keymap, f'{name}_up', f'{name}_left', f'{name}_down', f'{name}_right', joiner=' ')
    move = [(keys_for(keymap, 'up', 'down', 'left', 'right', joiner=' '), tr('D-pad / menus')),
            (sticks('left'), tr('Left stick')),
            (sticks('right'), tr('Right stick / look')),
            (keys_for(keymap, 'cross'), tr('Cross / confirm')),
            (keys_for(keymap, 'circle'), tr('Circle / back')),
            (keys_for(keymap, 'square', 'triangle'), tr('Square / Triangle')),
            (keys_for(keymap, 'l1', 'r1'), 'L1 / R1')]
    more = [(keys_for(keymap, 'l2', 'r2'), 'L2 / R2'), (keys_for(keymap, 'l3', 'r3'), 'L3 / R3'),
            (keys_for(keymap, 'options', 'create'), tr('Options / Create')),
            (keys_for(keymap, 'ps'), tr('PS button')), (keys_for(keymap, 'touchpad'), tr('Touchpad click')),
            (keys_for(keymap, 'mic'), tr('Microphone on/off')), (keys_for(keymap, 'sound'), tr('PS5 sound on/off')),
            (keys_for(keymap, 'picture'), tr('Picture fit')),
            (keys_for(keymap, 'mini'), tr('Mini player on top')),
            (keys_for(keymap, 'stats'), tr('Stream stats')),
            (fullscreen_keys(keymap), tr('Full screen'))]
    if mouse_aim:
        more.append((tr('Mouse') + ' · F2', tr('Aim / release mouse')))
    return [(tr('MOVE & LOOK'), move), (tr('MORE ACTIONS'), more)]


class ControlsGuide(QDialog):
    def __init__(self, parent, keymap=None, mouse_aim=False):
        super().__init__(parent)
        keymap = keymap or default_keymap()
        self.setWindowTitle('Orbit Play · ' + tr('Controls'))
        self.setWindowIcon(QIcon(str(ROOT / 'web/brand/icon.png')))
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.setStyleSheet(f'QDialog {{ background: {INK}; }} QLabel {{ color: {CREAM}; }}' + BUTTON_STYLE)
        self.texture = QPixmap(str(ROOT / 'web/brand/bitpress-background.png'))
        self.setFont(pixel_font(19))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(54, 30, 54, 30)
        layout.setSpacing(18)
        header = QHBoxLayout()
        header.addWidget(logo(42))
        eyebrow = QLabel(tr('PLAYER / FIELD GUIDE'))
        eyebrow.setStyleSheet(f'color: {YELLOW};')
        header.addWidget(eyebrow)
        header.addStretch()
        layout.addLayout(header)
        title = QLabel(tr('Make your move.'))
        title.setFont(pixel_font(42, True))
        layout.addWidget(title)
        columns = QHBoxLayout()
        columns.setSpacing(36)
        for heading, rows in guide_groups(keymap, mouse_aim):
            group = QVBoxLayout()
            group.setSpacing(16)
            label = QLabel(heading)
            label.setStyleSheet(f'color: {YELLOW};')
            group.addWidget(label)
            grid = QGridLayout()
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(12)
            for row, (key, action) in enumerate(rows):
                key_label = QLabel(key)
                key_label.setObjectName('key')
                key_label.setStyleSheet('background: #241923; padding: 6px 8px;')
                grid.addWidget(key_label, row, 0)
                action_label = QLabel(action)
                action_label.setStyleSheet(f'color: {MUTED};')
                grid.addWidget(action_label, row, 1)
            group.addLayout(grid)
            group.addStretch(1)  # columns of different lengths start level
            columns.addLayout(group)
        layout.addLayout(columns)
        note = QLabel((tr('Click the video to aim with the mouse; F2 releases it.') if mouse_aim else
                       tr('Click the video to focus.')) + ' ' + tr('Change these keys under Controls in Orbit Play.')
                      + ' ' + tr('Inputs release when you switch away.'))
        note.setWordWrap(True)
        note.setFont(pixel_font(17))
        note.setStyleSheet(f'color: {MUTED}; background: {INK}; padding: 10px;')
        layout.addWidget(note)
        footer = QHBoxLayout()
        footer.addWidget(QLabel('Esc  ' + tr('Back to game')))
        footer.addStretch()
        self.resume = QPushButton(tr('Back to game') + '  →')
        self.resume.setObjectName('resume')
        self.resume.setDefault(True)
        self.resume.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.resume.clicked.connect(self.accept)
        footer.addWidget(self.resume)
        layout.addLayout(footer)
        for widget in self.findChildren(QLabel) + self.findChildren(QPushButton):
            if widget not in (title, note):
                widget.setFont(pixel_font(18))
        # Pixelify draws 5 like an S, so key names use the system font.
        for widget in self.findChildren(QLabel, 'key'):
            font = QFont()
            font.setPixelSize(17)
            font.setBold(True)
            widget.setFont(font)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self.texture)
        tint = QColor(INK)
        tint.setAlpha(120)
        painter.fillRect(self.rect(), tint)
        painter.end()


class PlayerBar(QWidget):
    def __init__(self, parent, show_controls, toggle_stats, toggle_mic=None, keymap=None, toggle_fullscreen=None,
                 toggle_sound=None, toggle_mini=None):
        super().__init__(parent)
        self.setStyleSheet(f'QLabel {{ color: {CREAM}; }}' + BUTTON_STYLE)
        self.setFont(pixel_font(18))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(16)
        layout.addWidget(logo(30))
        self.now_playing = QLabel(tr('NOW PLAYING'))
        self.now_playing.setStyleSheet(f'color: {YELLOW};')
        layout.addWidget(self.now_playing)
        layout.addStretch()
        self.hint = QLabel('↑ ↓ ← → ' + tr('Move') + '   Enter ' + tr('Select') + '   Esc ' + tr('Back'))
        self.hint.setStyleSheet(f'color: {MUTED};')
        layout.addWidget(self.hint)
        layout.addStretch()
        keymap = keymap or default_keymap()
        self.mic_key = keys_for(keymap, 'mic').split(' / ')[0]
        self.mic = QPushButton()
        self.mic.setCheckable(True)
        self.set_mic(False)
        self.sound_key = keys_for(keymap, 'sound').split(' / ')[0]
        self.sound = QPushButton()
        self.set_sound(True)
        self.stats = QPushButton(keys_for(keymap, 'stats').split(' / ')[0] + '  ' + tr('Stats'))
        self.stats.setCheckable(True)
        self.controls = QPushButton('F1  ' + tr('Controls'))
        self.fullscreen = QPushButton(fullscreen_keys(keymap) + '  ' + tr('Full screen'))
        self.has_fullscreen = toggle_fullscreen is not None
        self.mini = QPushButton(keys_for(keymap, 'mini').split(' / ')[0] + '  ' + tr('Mini player'))
        self.has_mini = toggle_mini is not None
        buttons = [(self.stats, toggle_stats), (self.controls, show_controls)]
        if toggle_fullscreen:
            buttons.insert(1, (self.fullscreen, toggle_fullscreen))
        else:
            self.fullscreen.hide()
        if toggle_mini:
            buttons.insert(1, (self.mini, toggle_mini))
        else:
            self.mini.hide()
        if toggle_sound:
            buttons.insert(0, (self.sound, toggle_sound))
        else:
            self.sound.hide()
        if toggle_mic:
            buttons.insert(0, (self.mic, toggle_mic))
        else:
            self.mic.hide()
        for button, callback in buttons:
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
            button.clicked.connect(callback)
            layout.addWidget(button)
        for widget in self.findChildren(QLabel) + self.findChildren(QPushButton):
            widget.setFont(pixel_font(18))

    def set_mic(self, on):
        self.mic.setChecked(on)
        self.mic.setText(self.mic_key + '  ' + (tr('Mic on') if on else tr('Mic off')))

    def set_sound(self, on):
        self.sound.setText(self.sound_key + '  ' + (tr('Sound on') if on else tr('Sound off')))

    def resizeEvent(self, event):
        mini = 156 if self.has_mini else 0  # the mini player button and its spacing
        self.hint.setVisible(self.width() >= 1140 + mini)
        self.now_playing.setVisible(self.width() >= 900 + mini)
        # Their shortcuts still work, and the controls guide lists them.
        self.fullscreen.setVisible(self.has_fullscreen and self.width() >= 780 + mini)
        self.mini.setVisible(self.has_mini and self.width() >= 780)
        super().resizeEvent(event)
