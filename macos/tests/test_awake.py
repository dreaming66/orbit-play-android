import os
import subprocess
import sys
import unittest

from orbit_play import awake


class KeepAwakeTests(unittest.TestCase):
    def test_holds_once_and_releases_once(self):
        calls = []
        awake.HOLDERS['test'] = lambda: (calls.append('hold'), lambda: calls.append('release'))[1]
        try:
            keep = awake.KeepAwake('test')
            self.assertTrue(keep.start())
            self.assertTrue(keep.start())
            keep.stop()
            keep.stop()
            self.assertEqual(calls, ['hold', 'release'])
        finally:
            del awake.HOLDERS['test']

    def test_failures_never_reach_the_stream(self):
        def refuse():
            raise OSError('no session bus')

        def release():
            raise OSError('gone')
        awake.HOLDERS['refuse'], awake.HOLDERS['gone'] = refuse, lambda: release
        try:
            self.assertFalse(awake.KeepAwake('refuse').start())
            keep = awake.KeepAwake('gone')
            self.assertTrue(keep.start())
            keep.stop()
            self.assertFalse(awake.KeepAwake('plan9').start())
        finally:
            del awake.HOLDERS['refuse'], awake.HOLDERS['gone']

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS power assertions')
    def test_macos_lists_the_assertion_while_held(self):
        def held():
            # Only this process's assertion: an Orbit Play stream may be open on this Mac.
            listing = subprocess.run(['pmset', '-g', 'assertions'], capture_output=True, text=True).stdout
            return any(f'pid {os.getpid()}(' in line and awake.REASON in line and 'PreventUserIdleDisplaySleep' in line
                       for line in listing.splitlines())
        keep = awake.KeepAwake()
        self.assertTrue(keep.start())
        try:
            self.assertTrue(held())
        finally:
            keep.stop()
        self.assertFalse(held())


if __name__ == '__main__':
    unittest.main()
