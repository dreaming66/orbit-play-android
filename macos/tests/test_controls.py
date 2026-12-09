import unittest
from unittest.mock import patch

from orbit_play import controls, settings
from orbit_play.helper import FlowError


class KeymapTests(unittest.TestCase):
    def test_defaults_are_valid_and_match_the_previous_fixed_layout(self):
        keymap = controls.validate_keymap(controls.default_keymap())
        self.assertEqual(keymap['cross'], ['Enter', 'Space', 'MouseLeft'])
        self.assertEqual(keymap['circle'], ['Escape', 'Backspace', 'MouseRight'])
        self.assertEqual(keymap['touchpad'], ['Tab', 'MouseMiddle'])
        self.assertEqual(keymap['stats'], ['F'])
        self.assertEqual(keymap['sound'], ['N'])
        self.assertEqual(keymap['picture'], ['B'])
        self.assertEqual(keymap['mini'], ['T'])
        self.assertEqual(set(keymap), set(controls.ACTION_NAMES))

    def test_missing_actions_are_unassigned_and_copies_are_independent(self):
        source = {'cross': ['K']}
        keymap = controls.validate_keymap(source)
        self.assertEqual(keymap['cross'], ['K'])
        self.assertEqual(keymap['circle'], [])
        keymap['cross'].append('J')
        self.assertEqual(source['cross'], ['K'])

    def test_invalid_layouts_are_rejected(self):
        for keymap in [[], {'jump': ['A']}, {'cross': 'A'}, {'cross': ['A', 'B', 'C', 'D']},
                       {'cross': ['F1']}, {'cross': ['F2']}, {'cross': ['Ctrl']}, {'cross': [1]},
                       {'cross': ['A'], 'circle': ['A']}, {'cross': ['A', 'A']}]:
            with self.subTest(keymap=keymap), self.assertRaises(FlowError):
                controls.validate_keymap(keymap)

    def test_every_key_name_maps_to_qt(self):
        from orbit_play.inputs import MOUSE_NAMES, qt_keys
        for name in controls.KEY_NAMES - set(MOUSE_NAMES):
            with self.subTest(name=name):
                self.assertTrue(qt_keys(name))


class SettingsTests(unittest.TestCase):
    def test_a_layout_saved_before_an_action_existed_gets_its_free_default_key(self):
        saved = controls.default_keymap()
        del saved['sound']
        self.assertEqual(controls.validate_keymap(saved)['sound'], ['N'])
        saved['l3'] = ['N']  # N went to another action: sound stays unassigned
        self.assertEqual(controls.validate_keymap(saved)['sound'], [])
        cleared = dict(controls.default_keymap(), sound=[])
        self.assertEqual(controls.validate_keymap(cleared)['sound'], [])
        older = controls.default_keymap()
        del older['sound'], older['picture']
        self.assertEqual(controls.validate_keymap(older)['picture'], ['B'])
        # Layouts saved before 0.7.0 get the mini player's key where it's free.
        before = controls.default_keymap()
        del before['mini']
        self.assertEqual(controls.validate_keymap(before)['mini'], ['T'])
        before['square'] = ['Z', 'T']
        layout = controls.validate_keymap(before)
        self.assertEqual((layout['mini'], layout['square']), ([], ['Z', 'T']))

    def test_new_preferences_have_safe_defaults(self):
        value = settings.validate({})
        self.assertEqual((value['codec'], value['hardware_decoding'], value['rumble'], value['mouse_aim'], value['sound'], value['picture'], value['keyboard'], value['fullscreen']),
                         ('h264', True, 'normal', False, True, 'fit', True, False))

    def test_invalid_new_preferences_are_rejected(self):
        for change in [{'codec': 'av1'}, {'rumble': 'max'}, {'triggers': 1}, {'hardware_decoding': 'yes'}, {'sound': 0}, {'picture': 'zoom'}, {'picture': None}, {'keyboard': 'on'}, {'fullscreen': 1},
                       {'mouse_sensitivity': 0}, {'mouse_sensitivity': 11}, {'mouse_sensitivity': 2.5},
                       {'keys': {'cross': ['A'], 'circle': ['A']}}]:
            with self.subTest(change=change), self.assertRaises(FlowError):
                settings.validate(change)

    def test_each_platform_asks_for_its_own_hardware_decoder(self):
        self.assertEqual(settings.hardware_decoder('darwin'), 'videotoolbox')
        self.assertEqual(settings.hardware_decoder('win32'), 'd3d11va')
        self.assertEqual(settings.hardware_decoder('linux'), 'vulkan')
        self.assertEqual(settings.hardware_decoder('freebsd14'), '')

    def test_hud_and_theme_settings_validate(self):
        defaults = settings.validate({})
        self.assertIs(defaults['show_hud'], True)
        self.assertEqual(defaults['theme'], 'system')
        for theme in ('system', 'light', 'dark'):
            self.assertEqual(settings.validate({'theme': theme})['theme'], theme)
        self.assertIs(settings.validate({'show_hud': False})['show_hud'], False)
        for bad in ({'show_hud': 'yes'}, {'theme': 'neon'}):
            with self.subTest(bad=bad), self.assertRaises(FlowError):
                settings.validate(bad)

    def test_native_settings_follow_codec_decoder_and_rumble(self):
        from chiaki_py.lib import RumbleHapticsIntensity
        from chiaki_py.lib.core.common import Codec
        with patch('orbit_play.settings.sys.platform', 'win32'):
            native = settings.native({'codec': 'hevc', 'rumble': 'strong'})
        self.assertEqual((native.get_codec_local_ps5(), native.get_codec_remote_ps5()), (Codec.H265, Codec.H265))
        self.assertEqual(native.get_hardware_decoder(), 'd3d11va')
        self.assertEqual(native.get_rumble_haptics_intensity(), RumbleHapticsIntensity.Normal)
        hdr = settings.native({'codec': 'hevc_hdr'})
        self.assertEqual((hdr.get_codec_local_ps5(), hdr.get_codec_remote_ps5()), (Codec.H265_HDR, Codec.H265_HDR))
        native = settings.native({'hardware_decoding': False, 'rumble': 'off'})
        self.assertEqual(native.get_codec_local_ps5(), Codec.H264)
        self.assertEqual(native.get_hardware_decoder(), '')
        self.assertEqual(native.get_rumble_haptics_intensity(), RumbleHapticsIntensity.Off)
