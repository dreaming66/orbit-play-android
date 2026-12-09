"""The shared executable must handle worker input without opening the app."""
from pathlib import Path
from contextlib import redirect_stderr
import io
import logging
import subprocess
import sys
import unittest
from unittest.mock import patch

from orbit_play import engine


class EngineDispatchTests(unittest.TestCase):
    def test_native_registration_logs_export_only_bounded_numeric_fields(self):
        output = io.StringIO()
        logger = logging.getLogger('chiaki_py.lib')
        previous = logger.handlers[:], logger.level, logger.propagate, logging.root.manager.disable
        def reject(**kwargs):
            logger.error('Private account and key: fake-secret')
            logger.error('Regist received HTTP code 403')
            logger.error('Reported Application Reason: 0x80108b03 (fake-secret)')
            logger.error('Reported Application Reason: 0x123456789 (oversized)')
            logger.error('Regist received HTTP code 403 fake-secret')
            raise RuntimeError('fake-secret')
        with redirect_stderr(output), self.assertRaises(engine.RegistrationFailed):
            engine.register({'host': '10.23.0.2', 'account_id': 'fake-secret', 'pin': '12345678'}, reject, object())
        self.assertEqual(output.getvalue(), 'ORBIT_PLAY_REGISTRATION_HTTP:403\nORBIT_PLAY_REGISTRATION_REASON:80108b03\n')
        self.assertEqual(previous, (logger.handlers, logger.level, logger.propagate, logging.root.manager.disable))

    def test_registration_failure_has_fixed_redacted_marker(self):
        for error, marker in ((engine.RegistrationFailed('private-account'), 'ORBIT_PLAY_REGISTRATION_FAILED'),
                              (ImportError('private-path'), 'ORBIT_PLAY_ENGINE_ERROR')):
            output = io.StringIO()
            with patch.object(engine, 'main', side_effect=error), redirect_stderr(output), self.assertRaises(SystemExit) as result:
                engine.run()
            self.assertEqual(result.exception.code, 1)
            self.assertEqual(output.getvalue(), marker + '\n')

    def test_invalid_worker_input_is_bounded_and_redacted(self):
        secret = "fake-registration-secret-for-test"
        result = subprocess.run([sys.executable, "-m", "orbit_play", "--engine"],
                                input=secret, text=True, capture_output=True, timeout=5,
                                cwd=Path(__file__).resolve().parent.parent)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "ORBIT_PLAY_ENGINE_ERROR\n")
        self.assertNotIn(secret, result.stderr)
