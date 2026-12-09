"""The controller layout, and the controller check against stand-ins for SDL and its process."""
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest
from unittest.mock import Mock, patch

from orbit_play import controller_check
from orbit_play.controller_check import Check, Probe
from orbit_play.controls import PAD_ACTIONS, PAD_BUTTONS, default_pad, validate_pad
from orbit_play.helper import FlowError
from orbit_play.service import Service
from orbit_play.settings import defaults, validate
from orbit_play.storage import Store


class LayoutTests(unittest.TestCase):
    def test_every_button_sends_its_usual_input_until_changed(self):
        self.assertEqual(default_pad()['south'], 'cross')
        self.assertEqual(validate_pad({}), default_pad())
        self.assertEqual(validate({})['pad'], default_pad())
        self.assertEqual(defaults()['pad'], default_pad())
        # The usual inputs are a controller's own: each PS5 button once, the paddles nothing.
        usual = [action for _, _, action in PAD_BUTTONS if action]
        self.assertEqual(len(usual), len(set(usual)))
        self.assertTrue(set(usual) <= set(PAD_ACTIONS))
        changed = validate_pad({'south': 'circle', 'east': 'cross', 'right_paddle1': 'cross', 'left_stick': ''})
        self.assertEqual((changed['south'], changed['east'], changed['right_paddle1'], changed['left_stick'], changed['north']),
                         ('circle', 'cross', 'cross', '', 'triangle'))
        self.assertEqual(validate({'pad': {'misc1': 'touchpad'}})['pad']['misc1'], 'touchpad')

    def test_other_buttons_and_inputs_are_refused(self):
        for layout in ({'south': 'jump'}, {'elbow': 'cross'}, {'south': 7}, {'south': None}, {'south': ['cross']},
                       {'south': 'left_up'}, ['south'], 'cross', None):
            with self.subTest(layout=layout), self.assertRaises(FlowError) as error:
                validate_pad(layout)
            self.assertEqual(error.exception.code, 'settings')
        with self.assertRaises(FlowError):
            validate({'pad': {'south': 'jump'}})
        # A copy each time: changing one never changes the defaults.
        default_pad()['south'] = 'circle'
        self.assertEqual(default_pad()['south'], 'cross')


def fake_sdl(pads):
    """SDL's gamepad calls over `pads`: {id: {'type', 'name', 'wired', 'battery', 'held', 'axes', ...}}."""
    names = [name.upper() for name, _, _ in PAD_BUTTONS if not name.endswith('_trigger')]
    sdl = types.SimpleNamespace(**{'SDL_GAMEPAD_BUTTON_' + name: index for index, name in enumerate(names)})
    for index, name in enumerate(('LEFTX', 'LEFTY', 'RIGHTX', 'RIGHTY', 'LEFT_TRIGGER', 'RIGHT_TRIGGER')):
        setattr(sdl, 'SDL_GAMEPAD_AXIS_' + name, index)
    for index, name in enumerate(('UNKNOWN', 'STANDARD', 'XBOX360', 'XBOXONE', 'PS3', 'PS4', 'PS5', 'NINTENDO_SWITCH_PRO',
                                  'NINTENDO_SWITCH_JOYCON_LEFT', 'NINTENDO_SWITCH_JOYCON_RIGHT', 'NINTENDO_SWITCH_JOYCON_PAIR')):
        setattr(sdl, 'SDL_GAMEPAD_TYPE_' + name, index)
    for index, name in enumerate(('UNKNOWN', 'A', 'B', 'X', 'Y', 'CROSS', 'CIRCLE', 'SQUARE', 'TRIANGLE')):
        setattr(sdl, 'SDL_GAMEPAD_BUTTON_LABEL_' + name, index)
    sdl.SDL_JOYSTICK_CONNECTION_WIRED, sdl.SDL_JOYSTICK_CONNECTION_WIRELESS = 1, 2
    sdl.SDL_PROP_GAMEPAD_CAP_RUMBLE_BOOLEAN = b'SDL.joystick.cap.rumble'
    sdl.SDL_UpdateGamepads = Mock()
    sdl.SDL_GetGamepads = Mock(side_effect=lambda count: list(pads) + [0] if pads else None)
    sdl.SDL_free = Mock()
    sdl.SDL_GetGamepadTypeForID = lambda pad: pads[pad]['type']
    sdl.SDL_OpenGamepad = Mock(side_effect=lambda pad: pad if pad in pads else None)
    sdl.SDL_CloseGamepad = Mock()
    sdl.SDL_GamepadConnected = lambda pad: pad in pads
    sdl.SDL_GetGamepadType = lambda pad: pads[pad]['type']
    sdl.SDL_GetGamepadName = lambda pad: pads[pad]['name']
    sdl.SDL_GetGamepadConnectionState = lambda pad: 1 if pads[pad].get('wired') else 2 if 'wired' in pads[pad] else 0
    def power(pad, percent):
        percent._obj.value = pads[pad].get('battery', -1)
    sdl.SDL_GetGamepadPowerInfo = power
    sdl.SDL_GetGamepadProperties = lambda pad: pad
    sdl.SDL_GetBooleanProperty = lambda pad, name, default: pads[pad].get('rumble', default)
    sdl.SDL_GetNumGamepadTouchpads = lambda pad: pads[pad].get('touchpads', 0)
    sdl.SDL_GetGamepadButtonLabel = lambda pad, button: pads[pad].get('labels', {}).get(button, 0)
    sdl.SDL_GetGamepadButton = lambda pad, button: button in pads[pad].get('held', ())
    sdl.SDL_GetGamepadAxis = lambda pad, axis: pads[pad].get('axes', {}).get(axis, 0)
    sdl.SDL_RumbleGamepad = Mock()
    return sdl


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.pads = {}
        self.sdl = fake_sdl(self.pads)
        self.now = [100.0]
        self.check = Check(self.sdl, clock=lambda: self.now[0])

    def test_without_a_controller_it_looks_again_once_a_second(self):
        for _ in range(5):
            self.assertEqual(self.check.step(), {'connected': False})
        self.assertEqual(self.sdl.SDL_GetGamepads.call_count, 1)
        self.now[0] += 1.1
        self.check.step()
        self.assertEqual(self.sdl.SDL_GetGamepads.call_count, 2)
        self.sdl.SDL_OpenGamepad.assert_not_called()

    def test_a_dualsense_is_read_before_other_controllers(self):
        sdl = self.sdl
        self.pads[3] = {'type': sdl.SDL_GAMEPAD_TYPE_XBOXONE, 'name': b'Virtual pad'}
        self.pads[7] = {'type': sdl.SDL_GAMEPAD_TYPE_PS5, 'name': b'DualSense\tWireless  Controller', 'wired': True, 'battery': 80,
                        'rumble': True, 'touchpads': 1,
                        'labels': {sdl.SDL_GAMEPAD_BUTTON_SOUTH: sdl.SDL_GAMEPAD_BUTTON_LABEL_CROSS,
                                   sdl.SDL_GAMEPAD_BUTTON_EAST: sdl.SDL_GAMEPAD_BUTTON_LABEL_CIRCLE},
                        'held': {sdl.SDL_GAMEPAD_BUTTON_SOUTH, sdl.SDL_GAMEPAD_BUTTON_DPAD_UP},
                        'axes': {sdl.SDL_GAMEPAD_AXIS_LEFTX: 32767, sdl.SDL_GAMEPAD_AXIS_LEFTY: -32768,
                                 sdl.SDL_GAMEPAD_AXIS_RIGHTY: 16384, sdl.SDL_GAMEPAD_AXIS_LEFT_TRIGGER: 16384}}
        state = self.check.step()
        sdl.SDL_OpenGamepad.assert_called_once_with(7)
        sdl.SDL_free.assert_called_once()
        self.assertEqual(state, {'connected': True, 'name': 'DualSense Wireless Controller', 'kind': 'ps5', 'connection': 'usb',
                                 'battery': 80, 'rumble': True, 'touchpad': True, 'labels': {'south': 'Cross', 'east': 'Circle'},
                                 'buttons': ['south', 'dpad_up'], 'triggers': [0.5, 0.0], 'sticks': [[1.0, -1.0], [0.0, 0.5]]})
        # What it is and how it is connected is looked at again only now and then; what is held, every time.
        self.pads[7].update(wired=False, held=set())
        again = self.check.step()
        self.assertEqual((again['connection'], again['buttons']), ('usb', []))
        self.now[0] += 1.1
        self.assertEqual(self.check.step()['connection'], 'wireless')
        self.check.rumble()
        sdl.SDL_RumbleGamepad.assert_called_once_with(7, 0xc000, 0xc000, 400)

    def test_other_makes_are_named_by_what_they_are(self):
        sdl = self.sdl
        for kind, expected in ((sdl.SDL_GAMEPAD_TYPE_XBOXONE, 'xbox'), (sdl.SDL_GAMEPAD_TYPE_NINTENDO_SWITCH_PRO, 'switch'),
                               (sdl.SDL_GAMEPAD_TYPE_PS4, 'ps4'), (sdl.SDL_GAMEPAD_TYPE_STANDARD, 'other')):
            self.pads.clear()
            self.pads[2] = {'type': kind, 'name': b'Pad \xff\x00', 'labels': {sdl.SDL_GAMEPAD_BUTTON_SOUTH: sdl.SDL_GAMEPAD_BUTTON_LABEL_A}}
            check = Check(sdl)
            state = check.step()
            self.assertEqual((state['kind'], state['connection'], state['battery'], state['rumble'], state['touchpad'], state['labels']),
                             (expected, '', None, False, False, {'south': 'A'}))
            self.assertTrue(state['name'].isprintable())

    def test_an_unplugged_controller_is_let_go_and_the_next_one_found(self):
        sdl = self.sdl
        self.pads[7] = {'type': sdl.SDL_GAMEPAD_TYPE_PS5, 'name': b'DualSense'}
        self.assertTrue(self.check.step()['connected'])
        del self.pads[7]
        self.assertEqual(self.check.step(), {'connected': False})
        sdl.SDL_CloseGamepad.assert_called_once_with(7)
        self.check.rumble()   # nothing to rumble
        self.assertEqual(sdl.SDL_RumbleGamepad.call_args_list[-1].args, (7, 0, 0, 0))
        self.pads[9] = {'type': sdl.SDL_GAMEPAD_TYPE_XBOXONE, 'name': b'Xbox'}
        self.now[0] += 1.1
        self.assertEqual(self.check.step()['kind'], 'xbox')

    def test_the_real_sdl_has_every_button_and_name_the_check_uses(self):
        # In a process of its own: importing SDL here would run this test program again at exit.
        script = textwrap.dedent('''
            import ctypes
            from orbit_play.runtime import configure_engine
            configure_engine()
            import sdl3
            from orbit_play import controller_check
            from orbit_play.controls import PAD_BUTTONS
            buttons, axes = controller_check.pad_sources(sdl3)
            assert set(buttons) | set(axes) == {name for name, _, _ in PAD_BUTTONS}
            assert len(set(buttons.values())) == len(buttons)
            assert controller_check.kinds(sdl3)[sdl3.SDL_GAMEPAD_TYPE_PS5] == 'ps5'
            assert len(controller_check.face_labels(sdl3)) == 8
            for name in ('SDL_GetGamepads', 'SDL_OpenGamepad', 'SDL_CloseGamepad', 'SDL_GamepadConnected', 'SDL_GetGamepadName',
                         'SDL_GetGamepadPowerInfo', 'SDL_GetGamepadProperties', 'SDL_GetBooleanProperty', 'SDL_GetGamepadButtonLabel',
                         'SDL_GetGamepadConnectionState', 'SDL_GetNumGamepadTouchpads', 'SDL_RumbleGamepad', 'SDL_SetHint',
                         'SDL_HINT_MAC_BACKGROUND_APP', 'SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS', 'SDL_free', 'SDL_Quit'):
                assert hasattr(sdl3, name), name
            # The percentage is written through a C int, and hints are bytes, as the check passes them.
            assert sdl3.SDL_GetGamepadPowerInfo.argtypes[1] is ctypes.POINTER(ctypes.c_int)
            assert isinstance(sdl3.SDL_HINT_MAC_BACKGROUND_APP, bytes)
        ''')
        result = subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parent.parent,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)


STAND_IN = ('import sys, json\n'
            'print("not json"); print(json.dumps(["not", "a", "reading"]))\n'
            'print(json.dumps({"connected": True, "name": "Stand-in"}), flush=True)\n'
            'for line in sys.stdin:\n'
            '    print(json.dumps({"connected": True, "name": "Stand-in", "asked": line.strip()}), flush=True)\n')


class ProbeTests(unittest.TestCase):
    def probe(self, code=STAND_IN):
        probe = Probe(lambda: [sys.executable, '-c', code])
        self.addCleanup(probe.stop)
        return probe

    def wait(self, done):
        deadline = time.monotonic() + 5
        while not done() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(done())

    def test_the_latest_reading_is_kept_while_the_screen_asks_for_it(self):
        probe = self.probe()
        self.assertEqual(probe.read(), {'connected': False, 'running': False})
        probe.start()
        self.wait(lambda: probe.read().get('name') == 'Stand-in')
        self.assertEqual(probe.read(), {'connected': True, 'name': 'Stand-in', 'running': True})
        process = probe.process
        probe.start()   # opening the screen again starts no second check
        self.assertIs(probe.process, process)
        probe.rumble()
        self.wait(lambda: probe.read().get('asked') == 'rumble')
        probe.stop()
        self.assertIsNotNone(process.poll())
        self.assertEqual(probe.read(), {'connected': False, 'running': False})
        probe.rumble(); probe.stop()   # neither minds a check that is gone

    def test_a_check_nobody_reads_ends_by_itself(self):
        probe = self.probe()
        with patch.object(Probe, 'IDLE', .3):
            probe.start()
            process = probe.process
            self.wait(lambda: process.poll() is not None)
        self.assertFalse(probe.running())

    def test_a_check_that_ends_or_cannot_start_reads_as_no_controller(self):
        probe = self.probe('print(\'{"connected": true}\', flush=True)')
        probe.start()
        self.wait(lambda: not probe.running())
        self.wait(lambda: probe.read() == {'connected': False, 'running': False})
        missing = Probe(lambda: ['/nonexistent/orbit-play-controller-check'])
        missing.start()
        # Under emulation a program that doesn't exist can start and exit at once (127),
        # rather than fail to start: either way the screen soon reads no controller.
        self.wait(lambda: missing.read() == {'connected': False, 'running': False})


class ServiceTests(unittest.TestCase):
    def test_the_check_runs_for_the_controls_screen_but_never_beside_a_stream(self):
        with tempfile.TemporaryDirectory() as folder:
            service = Service(Store(folder))
            service.probe = probe = Mock()
            probe.read.return_value = {'connected': False, 'running': True}
            try:
                # These answer at once, like a passcode: they never wait for a running action.
                service.busy = True
                service.start('controller_open', {})
                probe.start.assert_called_once_with()
                self.assertEqual(service.controller_state(), {'connected': False, 'running': True})
                service.start('controller_rumble', {})
                probe.rumble.assert_called_once_with()
                service.start('controller_close', {})
                probe.stop.assert_called_once_with()
                # The player reads the controller during a stream: the check stays off.
                service.state['stage'] = 'playing'
                service.start('controller_open', {})
                probe.start.assert_called_once_with()
                self.assertEqual(service.controller_state(), {'connected': False, 'running': False, 'streaming': True})
                service.busy = False
                service.saved['registration'] = {'fixture': True}
                service.helper = Mock()
                with patch.object(service, 'refresh', side_effect=FlowError('unreachable', 'off')), self.assertRaises(FlowError):
                    service.play({})
                self.assertEqual(probe.stop.call_count, 2)   # starting to play ends it
            finally:
                service.close()
            self.assertEqual(probe.stop.call_count, 3)


if __name__ == '__main__':
    unittest.main()
