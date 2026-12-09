"""Keyboard and mouse layout for the player: PS5 actions, key names and validation.

Key names are shared with the interface (web/app.js) and mapped to Qt keys in
inputs.py. Each action takes at most three keys or mouse buttons, and a key or
button belongs to one action at most. F1 always opens the controls guide and
F2 always switches mouse aiming, so neither can be assigned.
"""
from .helper import FlowError
from .i18n import N_, tr

# Actions in the order the Controls screen and the in-player guide list them.
ACTIONS = (
    ('up', N_('D-pad up')), ('down', N_('D-pad down')), ('left', N_('D-pad left')), ('right', N_('D-pad right')),
    ('cross', N_('Cross')), ('circle', N_('Circle')), ('square', N_('Square')), ('triangle', N_('Triangle')),
    ('l1', N_('L1')), ('r1', N_('R1')), ('l2', N_('L2')), ('r2', N_('R2')), ('l3', N_('L3')), ('r3', N_('R3')),
    ('options', N_('Options')), ('create', N_('Create')), ('ps', N_('PS button')), ('touchpad', N_('Touchpad click')),
    ('left_up', N_('Left stick up')), ('left_down', N_('Left stick down')),
    ('left_left', N_('Left stick left')), ('left_right', N_('Left stick right')),
    ('right_up', N_('Right stick up')), ('right_down', N_('Right stick down')),
    ('right_left', N_('Right stick left')), ('right_right', N_('Right stick right')),
    ('mic', N_('Microphone on/off')), ('sound', N_('PS5 sound on/off')), ('picture', N_('Picture: fit, fill or stretch')),
    ('mini', N_('Mini player, always on top')), ('stats', N_('Stream statistics')),
)
# Actions added after layouts could be saved: a saved layout without them gets
# their default keys where no other action uses those keys.
LATER_ACTIONS = ('sound', 'picture', 'mini')
ACTION_NAMES = dict(ACTIONS)
MAX_KEYS = 3

LETTERS = tuple(chr(code) for code in range(ord('A'), ord('Z') + 1))
DIGITS = tuple(str(digit) for digit in range(10))
NAMED = ('Up', 'Down', 'Left', 'Right', 'Enter', 'Space', 'Escape', 'Backspace', 'Tab', 'Shift',
         'Comma', 'Period', 'Slash', 'Semicolon', 'Quote', 'BracketLeft', 'BracketRight',
         'Minus', 'Equal', 'Backslash', 'Backquote', 'Insert', 'Delete', 'Home', 'End',
         'PageUp', 'PageDown', *(f'F{number}' for number in range(3, 13)))
MOUSE_BUTTONS = ('MouseLeft', 'MouseRight', 'MouseMiddle')
KEY_NAMES = frozenset(LETTERS + DIGITS + NAMED + MOUSE_BUTTONS)
# How each key is written in the guide.
LABELS = {'Up': '↑', 'Down': '↓', 'Left': '←', 'Right': '→', 'Escape': N_('Esc'), 'Comma': ',',
          'Period': '.', 'Slash': '/', 'Semicolon': ';', 'Quote': "'", 'BracketLeft': '[',
          'BracketRight': ']', 'Minus': '-', 'Equal': '=', 'Backslash': '\\', 'Backquote': '`',
          'PageUp': N_('Page Up'), 'PageDown': N_('Page Down'), 'MouseLeft': N_('Left click'),
          'MouseRight': N_('Right click'), 'MouseMiddle': N_('Middle click')}

DEFAULT_KEYMAP = {
    'up': ['Up'], 'down': ['Down'], 'left': ['Left'], 'right': ['Right'],
    'cross': ['Enter', 'Space', 'MouseLeft'], 'circle': ['Escape', 'Backspace', 'MouseRight'],
    'square': ['Z'], 'triangle': ['X'],
    'l1': ['Q'], 'r1': ['E'], 'l2': ['1'], 'r2': ['3'], 'l3': ['C'], 'r3': ['V'],
    'options': ['O'], 'create': ['R'], 'ps': ['P'], 'touchpad': ['Tab', 'MouseMiddle'],
    'left_up': ['W'], 'left_down': ['S'], 'left_left': ['A'], 'left_right': ['D'],
    'right_up': ['I'], 'right_down': ['K'], 'right_left': ['J'], 'right_right': ['L'],
    'mic': ['M'], 'sound': ['N'], 'picture': ['B'], 'mini': ['T'], 'stats': ['F'],
}


def default_keymap():
    return {action: list(keys) for action, keys in DEFAULT_KEYMAP.items()}


# A controller's buttons by where they sit, which is how SDL names them for every make of
# controller, and the PS5 input each one sends unless the user changes it. The two triggers
# stay analogue while they send L2 or R2.
PAD_BUTTONS = (
    ('south', N_('Bottom face button'), 'cross'), ('east', N_('Right face button'), 'circle'),
    ('west', N_('Left face button'), 'square'), ('north', N_('Top face button'), 'triangle'),
    ('dpad_up', N_('D-pad up'), 'up'), ('dpad_down', N_('D-pad down'), 'down'),
    ('dpad_left', N_('D-pad left'), 'left'), ('dpad_right', N_('D-pad right'), 'right'),
    ('left_shoulder', N_('Left shoulder button'), 'l1'), ('right_shoulder', N_('Right shoulder button'), 'r1'),
    ('left_trigger', N_('Left trigger'), 'l2'), ('right_trigger', N_('Right trigger'), 'r2'),
    ('left_stick', N_('Left stick click'), 'l3'), ('right_stick', N_('Right stick click'), 'r3'),
    ('start', N_('Start button (Options, Menu, +)'), 'options'), ('back', N_('Back button (Create, View, −)'), 'create'),
    ('guide', N_('Home button (PS, Xbox, Home)'), 'ps'), ('touchpad', N_('Touchpad click'), 'touchpad'),
    ('misc1', N_('Extra button (mute, Share, Capture)'), 'mic'),
    ('right_paddle1', N_('Back paddle, upper right'), ''), ('left_paddle1', N_('Back paddle, upper left'), ''),
    ('right_paddle2', N_('Back paddle, lower right'), ''), ('left_paddle2', N_('Back paddle, lower left'), ''),
)
NOTHING = N_('Nothing')
# What a controller button can send: a PS5 button, the microphone switch, or nothing.
PAD_ACTIONS = ('cross', 'circle', 'square', 'triangle', 'up', 'down', 'left', 'right', 'l1', 'r1', 'l2', 'r2',
               'l3', 'r3', 'options', 'create', 'ps', 'touchpad', 'mic', '')


def default_pad():
    return {button: action for button, _, action in PAD_BUTTONS}


def validate_pad(value):
    """Return a complete, independent copy of a controller layout, or raise FlowError. Several
    buttons may send the same input; a button left out keeps its usual one."""
    result = default_pad()
    if not isinstance(value, dict) or set(value) - set(result):
        raise FlowError('settings', tr('Invalid controller buttons.'))
    for button, action in value.items():
        if type(action) is not str or action not in PAD_ACTIONS:
            raise FlowError('settings', tr('Choose a PS5 button for each controller button.'))
        result[button] = action
    return result


def label(key):
    """How a key is written in the guide and in messages, in the interface language."""
    return tr(LABELS[key]) if key in LABELS else key


def validate_keymap(value):
    """Return a complete, independent copy of a layout, or raise FlowError."""
    if not isinstance(value, dict) or set(value) - set(ACTION_NAMES):
        raise FlowError('settings', tr('Invalid controls.'))
    result, owners = {}, {}
    for action in ACTION_NAMES:
        keys = value.get(action, [])
        if action in LATER_ACTIONS and action not in value:
            saved = {key for names in value.values() if isinstance(names, list) for key in names}
            keys = [key for key in DEFAULT_KEYMAP[action] if key not in saved]
        if not isinstance(keys, list) or len(keys) > MAX_KEYS:
            raise FlowError('settings', tr('Each action takes at most {max_keys} keys.', max_keys=MAX_KEYS))
        for key in keys:
            if type(key) is not str or key not in KEY_NAMES:
                raise FlowError('settings', tr('Choose a supported key for each action.'))
            if key in owners:
                raise FlowError('settings', tr('{value0} is assigned to more than one action.', value0=label(key)))
            owners[key] = action
        result[action] = list(keys)
    return result
