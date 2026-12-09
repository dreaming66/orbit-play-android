import io
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from orbit_play import updates
from orbit_play.helper import FlowError
from orbit_play.service import Service
from orbit_play.storage import Store


class VersionTests(unittest.TestCase):
    def test_versions_order_with_prereleases_before_releases(self):
        ordered = ['0.2.0-alpha.3', '0.2.0-beta.1', '0.2.0-beta.2', '0.2.0-rc.1', '0.2.0', '0.3.0', '0.10.0', '1.0.0']
        for older, newer in zip(ordered, ordered[1:]):
            self.assertTrue(updates.newer(newer, older), (older, newer))
            self.assertFalse(updates.newer(older, newer))
        self.assertFalse(updates.newer('0.3.0', '0.3.0'))
        for invalid in [None, 3, '', 'v1.0.0', '1.0', '1.0.0-dev', '1.0.0/../x', '9' * 60 + '.0.0']:
            self.assertIsNone(updates.parse(invalid))
            self.assertFalse(updates.newer(invalid, '0.1.0'))

    def test_release_page_is_built_from_the_version_only(self):
        self.assertEqual(updates.release_page('0.4.0'), 'https://github.com/saawant12/orbit-play-ps5/releases/tag/v0.4.0')
        with self.assertRaises(ValueError):
            updates.release_page('0.4.0?x=1')

    def test_fetch_reads_the_tag_and_rejects_anything_else(self):
        def respond(body):
            return Mock(return_value=io.BytesIO(json.dumps(body).encode()))
        with patch('orbit_play.updates.urllib.request.urlopen', respond({'tag_name': 'v0.4.0', 'html_url': 'https://evil.example'})) as opened:
            self.assertEqual(updates.fetch_latest(), '0.4.0')
        request = opened.call_args[0][0]
        self.assertEqual(request.full_url, updates.LATEST)
        self.assertTrue(request.get_header('User-agent').startswith('Orbit-Play/'))
        for body in [{'tag_name': '0.4.0'}, {'tag_name': 'v0.4'}, [], {'name': 'v0.4.0'}]:
            with self.subTest(body=body), patch('orbit_play.updates.urllib.request.urlopen', respond(body)), self.assertRaises(ValueError):
                updates.fetch_latest()


class ServiceUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        self.now = 1_800_000_000
        self.latest = Mock(return_value='99.0.0')
        self.opened = []
        self.service = Service(self.store, latest_release=self.latest, open_url=self.opened.append,
                               clock=lambda: self.now)

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def test_checks_at_most_daily_and_offers_the_release_page(self):
        self.service.check_updates()
        self.service.check_updates()
        self.assertEqual(self.latest.call_count, 1)
        self.assertEqual(self.service.snapshot()['update'], {'version': '99.0.0'})
        self.assertEqual(self.store.load()['updates'], {'enabled': True, 'checked': self.now, 'latest': '99.0.0'})
        self.now += updates.INTERVAL
        self.service.check_updates()
        self.assertEqual(self.latest.call_count, 2)
        self.service.start('open_update', {})
        self.assertEqual(self.opened, ['https://github.com/saawant12/orbit-play-ps5/releases/tag/v99.0.0'])

    def test_a_failed_check_is_retried_and_recorded_without_detail(self):
        self.latest.side_effect = OSError('offline private-detail')
        self.service.check_updates()
        self.assertNotIn('checked', self.service.saved['updates'])
        self.latest.side_effect = None
        self.service.check_updates()
        self.assertEqual(self.latest.call_count, 2)
        events = json.dumps(self.service.diagnostics()['events'])
        self.assertIn('update_check', events)
        self.assertNotIn('private-detail', events)

    def test_turning_checks_off_stops_them_and_hides_the_notice(self):
        self.service.check_updates()
        self.service.start('update_check', {'enabled': False})
        snapshot = self.service.snapshot()
        self.assertIsNone(snapshot['update'])
        self.assertFalse(snapshot['update_check'])
        self.now += updates.INTERVAL * 2
        self.service.check_updates()
        self.assertEqual(self.latest.call_count, 1)
        with self.assertRaises(FlowError):
            self.service.start('open_update', {})
        self.service.forget({})
        self.assertFalse(Service(self.store).updates_enabled())
        with self.assertRaises(FlowError):
            self.service.start('update_check', {'enabled': 'no'})

    def test_an_older_or_equal_release_is_not_offered(self):
        self.latest.return_value = '0.0.1'
        self.service.check_updates()
        self.assertIsNone(self.service.snapshot()['update'])
