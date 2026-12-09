import base64
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from orbit_play import __version__
from orbit_play.helper import FlowError, lan_address
from orbit_play.service import Service, identity
from orbit_play.settings import defaults
from orbit_play.storage import Store


class FakeHelper:
    def __init__(self, host, token=""):
        self.host, self.token = host, token
        self.user = {"user":"Test user", "user_id":1, "account_id":base64.b64encode(b"12345678").decode(), "activated":True}
        self.firmware = "13.60"
        self.live_repair = True
        self.calls = []
        self.version = __version__
        self.protocol = 3
        self.setup_available = True

    log = None
    # The key a PS5 gives a computer that entered its trust code (None: it cannot save one), and
    # every (address, key) a computer asked a PS5 to forget.
    home_key = "d" * 64
    forgotten = []
    # What GET /v1/games answers, every (address, title) started, and every address turned off.
    games = []
    started = []
    turned_off = []

    def request(self, method, path, code=None, proof=None, extra=None, limit=8192):
        self.calls.append((method,path))
        if path == "/v1/health":
            return {"app":"orbit-play", "protocol":self.protocol, "version":self.version, "setup_available":self.setup_available}
        if not self.token:
            raise FlowError("locked", "Trust this computer")
        if path == "/v1/trust/key" and method == "POST":
            # Only the trust code's own token gets a key, and only a PS5 that can save it.
            if self.token != "a" * 64 or self.home_key is None:
                raise FlowError("helper", "The PS5 helper could not complete that request.")
            return {"key": self.home_key}
        if path == "/v1/trust/forget" and method == "POST":
            FakeHelper.forgotten.append((self.host, self.token))
            return {"state": "forgotten"}
        if path == "/v1/games" and method == "GET":
            return {"games": self.games}
        if path.startswith("/v1/games/") and path.endswith("/launch") and method == "POST":
            if proof != "c" * 64:
                raise FlowError("session_expired", "The PS5 profile or connection changed.")
            FakeHelper.started.append((self.host, path[10:19]))
            return {"state": "started"}
        if path == "/v1/power/off" and method == "POST":
            FakeHelper.turned_off.append(self.host)
            return {"state": "turning_off"}
        if path == "/v1/status":
            return dict(self.user, firmware=self.firmware)
        if path == "/v1/pair":
            if method == "POST":
                return {"state": "preparing", "live_repair": self.live_repair}
            return dict(self.user, state="ready", pin="01234567")
        if path == "/v1/cancel":
            return {"state": "cancelling"}
        if path == '/v1/session':
            return dict(self.user, proof='c'*64) if method == 'GET' else {'state': 'active', 'renew_after': 10, 'live_repair': self.live_repair}
        if path == '/v1/session/end':
            return {'state': 'released'}
        if path == '/v1/log' and method == 'GET' and self.log is not None:
            return {'log': self.log}
        raise AssertionError(path)

    def unlock(self, code):
        if code != "123456":
            raise FlowError("code", "Wrong code")
        self.token = "a" * 64


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        FakeHelper.forgotten, FakeHelper.games, FakeHelper.started, FakeHelper.turned_off = [], [], [], []
        self.service = Service(self.store, FakeHelper)

    def tearDown(self):
        self.temp.cleanup()

    def offline_helper(self, online):
        class OfflineHelper(FakeHelper):
            def request(self, method, path, **kwargs):
                if not online[0]:
                    raise FlowError('unreachable', 'offline')
                return super().request(method, path, **kwargs)
        self.service.helper_factory = OfflineHelper

    def test_launch_starts_the_helper_then_asks_for_the_trust_code(self):
        online = [False]
        self.offline_helper(online)
        def start(host, data, manager_port, loader_port):
            online[0] = True
            return 'payload-manager'
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.start_helper', side_effect=start) as started:
            with self.assertRaises(FlowError) as error:
                self.service.launch({'host': '10.23.0.2', 'manager_port': '9090'})
        self.assertEqual(error.exception.code, 'locked')
        started.assert_called_once_with('10.23.0.2', b'elf', 9090, 9021)
        self.assertEqual(self.service.snapshot()['loader'], {'manager_port': 9090, 'loader_port': 9021})
        self.assertEqual(Store(self.temp.name).load()['loader'], {'manager_port': 9090, 'loader_port': 9021})
        self.assertIn({'seconds': 0, 'operation': 'launch', 'result': 'payload-manager'},
                      [dict(event, seconds=0) for event in self.service.events])

    def test_launch_uses_a_helper_that_is_already_running(self):
        with patch('orbit_play.service.loader.start_helper') as started, self.assertRaises(FlowError) as error:
            self.service.launch({'host': '10.23.0.2'})
        started.assert_not_called()
        self.assertEqual(error.exception.code, 'locked')

    def test_lost_launch_reply_still_finds_the_started_helper_without_resending(self):
        online = [False]
        self.offline_helper(online)
        def start(*args):
            online[0] = True
            raise FlowError('launch_unconfirmed', 'Lost launch reply')
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.start_helper', side_effect=start) as started, \
                self.assertRaises(FlowError) as error:
            self.service.launch({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'locked')
        started.assert_called_once()
        self.assertEqual(self.service.helper_version, __version__)

    def test_failed_launch_to_another_console_clears_previous_profile(self):
        self.trusted()
        old_helper = self.service.helper
        old_helper.calls.clear()
        self.offline_helper([False])
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.start_helper', side_effect=FlowError('loader_unreachable', 'offline')):
            self.service._run('launch', {'host': '10.23.0.3'})
        state = self.service.snapshot()
        self.assertEqual(state['host'], '10.23.0.3')
        self.assertIsNone(state['user'])
        self.assertFalse(state['can_restore'])
        self.assertFalse(state['can_prepare'])
        self.assertEqual(old_helper.calls, [])

    def test_unconfirmed_launch_timeout_preserves_error_without_resending(self):
        import itertools
        self.offline_helper([False])
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.start_helper', side_effect=FlowError('launch_unconfirmed', 'Lost launch reply')) as started, \
                patch('orbit_play.service.time.monotonic', side_effect=itertools.count(0, 15)), \
                patch.object(self.service.cancel, 'wait'), self.assertRaises(FlowError) as error:
            self.service.launch({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'launch_unconfirmed')
        started.assert_called_once()
        self.assertNotIn('loader', self.store.load())

    def test_launch_asks_to_stop_a_different_helper_version_first(self):
        class OldHelper(FakeHelper):
            def __init__(self, *args):
                super().__init__(*args)
                self.version = '0.1.0-beta.12'
        self.service.helper_factory = OldHelper
        with patch('orbit_play.service.loader.start_helper') as started, self.assertRaises(FlowError) as error:
            self.service.launch({'host': '10.23.0.2'})
        started.assert_not_called()
        self.assertEqual(error.exception.code, 'version_mismatch')
        self.assertIn('Replace helper on PS5', str(error.exception))

    def replaceable(self, version='0.5.0', trusted=True, quit_error=None, quits=False):
        """A helper of another version on the PS5, which start_helper below replaces with this one."""
        console = {'running': True, 'version': version, 'calls': []}
        class Console(FakeHelper):
            def request(self, method, path, **kwargs):
                console['calls'].append((method, path, bool(self.token)))
                if not console['running']:
                    raise FlowError('unreachable', 'offline')
                if path == '/v1/health':
                    return {'app': 'orbit-play', 'protocol': 3, 'version': console['version'], 'pid': 93,
                            'setup_available': True}
                if path == '/v1/quit':
                    if not quits:
                        raise FlowError('route', 'a helper from before 0.6.0')
                    if quit_error:
                        raise FlowError(quit_error, 'refused')
                    console['running'] = False
                    return {'state': 'stopping'}
                return super().request(method, path, **kwargs)
        self.service.helper_factory = Console
        if trusted:
            self.service.saved.update(host='10.23.0.2', token='a' * 64)
        def start(*args):
            console.update(running=True, version=__version__)
            return 'payload-manager'
        return console, start

    def test_replace_asks_a_trusted_newer_helper_to_stop_then_starts_this_version(self):
        console, start = self.replaceable(version='99.0.0', quits=True)
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.start_helper', side_effect=start) as started, \
                patch('orbit_play.service.loader.PayloadManager') as manager:
            self.service.replace({'host': '10.23.0.2'})
        self.assertIn(('POST', '/v1/quit', True), console['calls'])
        manager.assert_not_called()
        started.assert_called_once()
        self.assertEqual(self.service.helper_version, __version__)
        self.assertIn('replace', [event['operation'] for event in self.service.events])

    def test_replace_never_stops_a_helper_during_a_stream(self):
        console, start = self.replaceable(version='99.0.0', quit_error='streaming', quits=True)
        with patch('orbit_play.service.loader.start_helper', side_effect=start) as started, \
                patch('orbit_play.service.loader.PayloadManager') as manager, self.assertRaises(FlowError) as error:
            self.service.replace({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'streaming')
        self.assertTrue(console['running'])
        manager.assert_not_called()
        started.assert_not_called()

    def test_replace_stops_an_older_helper_through_payload_manager(self):
        for trusted in (True, False):
            with self.subTest(trusted=trusted):
                console, start = self.replaceable(trusted=trusted)
                manager = Mock()
                manager.return_value.stop.side_effect = lambda pid: console.update(running=False)
                with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                        patch('orbit_play.service.loader.start_helper', side_effect=start) as started, \
                        patch('orbit_play.service.loader.PayloadManager', manager):
                    try:
                        self.service.replace({'host': '10.23.0.2', 'manager_port': '9090'})
                    except FlowError as error:
                        self.assertEqual(error.code, 'locked', str(error))  # the new helper wants its trust code
                manager.assert_called_with('10.23.0.2', 9090)
                manager.return_value.stop.assert_called_once_with(93)
                started.assert_called_once()

    def test_replace_without_payload_manager_explains_the_manual_stop(self):
        from orbit_play import loader
        console, start = self.replaceable(trusted=False)
        manager = Mock()
        manager.return_value.probe.side_effect = loader.Unavailable()
        with patch('orbit_play.service.loader.start_helper', side_effect=start) as started, \
                patch('orbit_play.service.loader.PayloadManager', manager), self.assertRaises(FlowError) as error:
            self.service.replace({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'replace_manual')
        self.assertIn('Stop orbit-play.elf in Payload Manager', str(error.exception))
        manager.return_value.stop.assert_not_called()
        started.assert_not_called()

    def test_launch_reports_a_helper_that_never_answers(self):
        import itertools
        self.offline_helper([False])
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.start_helper', return_value='elf-loader'), \
                patch('orbit_play.service.time.monotonic', side_effect=itertools.count(0, 15)), \
                patch.object(self.service.cancel, 'wait'), self.assertRaises(FlowError) as error:
            self.service.launch({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'launch_timeout')

    def test_unreachable_find_offers_to_start_the_helper(self):
        self.offline_helper([False])
        with self.assertRaises(FlowError) as error:
            self.service.find({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'unreachable')
        self.assertIn('Start helper on PS5', str(error.exception))

    def test_launch_rejects_invalid_ports_before_contacting_anything(self):
        with patch('orbit_play.service.loader.start_helper') as started, self.assertRaises(FlowError) as error:
            self.service.launch({'host': '10.23.0.2', 'loader_port': '70000'})
        self.assertEqual(error.exception.code, 'port')
        started.assert_not_called()

    def trusted(self):
        with self.assertRaises(FlowError):
            self.service.find({"host":"10.23.0.2"})
        self.service.trust({"code":"123456"})

    def registration(self):
        return {"host":"10.23.0.2", "target":"PS5_1", "regist_key":"test-only", "nickname":"Test", "morning":"00"*16}

    def test_play_opens_and_releases_live_session(self):
        self.paired();helper=self.service.helper;helper.calls.clear()
        with patch.object(self.service,'_stream'):
            self.service.play({})
        calls=helper.calls
        self.assertLess(calls.index(('GET','/v1/session')),calls.index(('POST','/v1/session')))
        self.assertLess(calls.index(('POST','/v1/session')),calls.index(('POST','/v1/session/end')))
        self.assertIsNone(self.service.session_proof)

    def test_stream_error_still_releases_live_session(self):
        self.paired();helper=self.service.helper;helper.calls.clear()
        with patch.object(self.service,'_stream',side_effect=FlowError('stream_failed','failed')):
            with self.assertRaises(FlowError):self.service.play({})
        self.assertIn(('POST','/v1/session/end'),helper.calls)

    def test_lost_acquire_response_still_attempts_release(self):
        self.paired();helper=self.service.helper;original=helper.request
        def request(method,path,**kwargs):
            if (method,path)==('POST','/v1/session'):raise FlowError('unreachable','lost response')
            return original(method,path,**kwargs)
        helper.request=request
        with patch.object(self.service,'_stream') as stream,self.assertRaises(FlowError):self.service.play({})
        stream.assert_not_called()
        self.assertIn(('POST','/v1/session/end'),helper.calls)

    def test_session_identity_mismatch_never_applies_permission(self):
        self.paired();helper=self.service.helper;original=helper.request
        def request(method,path,**kwargs):
            result=original(method,path,**kwargs)
            if (method,path)==('GET','/v1/session'):result['user_id']=2
            return result
        helper.request=request;helper.calls.clear()
        with patch.object(self.service,'_stream') as stream,self.assertRaises(FlowError) as error:self.service.play({})
        self.assertEqual(error.exception.code,'user_changed');stream.assert_not_called()
        self.assertNotIn(('POST','/v1/session'),helper.calls)

    def test_local_addresses_only(self):
        for value in ["127.0.0.1", "8.8.8.8", "example.com", "http://10.23.0.2", "10.23.0.2:80", "169.254.169.254", "::1", "2130706433"]:
            with self.subTest(value=value), self.assertRaises(FlowError):
                lan_address(value)
        self.assertEqual(lan_address("10.23.0.2"), "10.23.0.2")

    def test_trust_and_secret_redaction(self):
        self.trusted()
        snapshot = json.dumps(self.service.snapshot())
        self.assertEqual(self.service.state["stage"], "pair")
        self.assertNotIn(self.service.helper.token, snapshot)
        self.assertNotIn(self.service.status["account_id"], snapshot)
        if os.name == "posix":  # Windows protects the per-user AppData folder by its ACL instead
            self.assertEqual(stat.S_IMODE((Path(self.temp.name)/"console.json").stat().st_mode),0o600)

    def test_a_trusted_computer_gets_its_own_key_and_needs_no_code_after_a_restart(self):
        self.trusted()
        self.assertIn(('POST', '/v1/trust/key'), self.service.helper.calls)
        # The PS5's key for this computer is what is used and saved, not the trust code's token.
        self.assertEqual(self.service.helper.token, 'd' * 64)
        self.assertEqual(self.store.load()['token'], 'd' * 64)
        self.assertEqual(self.service.state['message'], '')
        # The app and the helper both restarted: the saved key opens the helper, no code is asked for.
        created = []
        def factory(host, token=''):
            created.append(FakeHelper(host, token))
            return created[-1]
        later = Service(self.store, factory)
        later.find({'host': '10.23.0.2'})
        self.assertEqual(created[0].token, 'd' * 64)
        self.assertEqual(later.state['stage'], 'pair')
        self.assertNotIn(('POST', '/v1/trust/key'), created[0].calls)

    def test_a_ps5_that_cannot_save_this_computer_still_trusts_it_for_now(self):
        self.addCleanup(setattr, FakeHelper, 'home_key', 'd' * 64)
        for answer in (None, 'not a key'):
            with self.subTest(answer=answer):
                FakeHelper.home_key = answer
                self.service.change({})
                self.service.saved.pop('token', None)
                self.trusted()
                self.assertEqual(self.service.state['stage'], 'pair')
                self.assertEqual(self.store.load()['token'], 'a' * 64)
                self.assertIn('ask for its code again', self.service.state['message'])
                self.assertEqual([event['result'] for event in self.service.events if event['operation'] == 'trust_key'][-1], 'failed')

    def keyed_helpers(self):
        """PS5s that each give this computer a key of their own and take no other PS5's key."""
        class Keyed(FakeHelper):
            def __init__(self, host, token=''):
                super().__init__(host, token)
                self.home_key = hashlib.sha256(host.encode()).hexdigest()

            def request(self, method, path, **kwargs):
                if path != '/v1/health' and self.token not in ('', 'a' * 64, self.home_key):
                    raise FlowError('locked', 'Trust this computer')
                return super().request(method, path, **kwargs)
        self.service.helper_factory = Keyed
        return {host: hashlib.sha256(host.encode()).hexdigest() for host in ('10.23.0.2', '10.23.0.3')}

    def two_consoles(self):
        """10.23.0.2 trusted and paired, then 10.23.0.3 trusted: the second is the selected one."""
        keys = self.keyed_helpers()
        self.paired()
        with self.assertRaises(FlowError) as error:
            self.service.find({'host': '10.23.0.3'})
        self.assertEqual(error.exception.code, 'locked')
        self.service.trust({'code': '123456'})
        return keys

    def test_each_saved_ps5_keeps_its_own_trust_and_pairing(self):
        keys = self.two_consoles()
        saved = self.store.load()
        self.assertEqual((saved['host'], saved['token'], saved['registration']), ('10.23.0.3', keys['10.23.0.3'], None))
        self.assertEqual(saved['consoles'], {'10.23.0.2': {'token': keys['10.23.0.2'], 'identity': identity(self.service.status)}})
        self.assertEqual(self.service.state['stage'], 'pair')
        snapshot = self.service.snapshot()
        self.assertEqual(snapshot['consoles'], [
            {'host': '10.23.0.3', 'name': '', 'console_name': '', 'selected': True, 'paired': False, 'away': False},
            {'host': '10.23.0.2', 'name': '', 'console_name': 'Test', 'selected': False, 'paired': True, 'away': False}])
        for key in keys.values():
            self.assertNotIn(key, json.dumps(snapshot))
            self.assertNotIn(key, json.dumps(self.service.diagnostics()))
        # Back to the first one: its own key and pairing, no code.
        self.service.change({})
        self.service.find({'host': '10.23.0.2'})
        self.assertEqual(self.service.helper.token, keys['10.23.0.2'])
        self.assertEqual(self.service.state['stage'], 'ready')
        saved = self.store.load()
        self.assertEqual((saved['host'], saved['token'], saved['registration']), ('10.23.0.2', keys['10.23.0.2'], self.registration()))
        self.assertEqual(list(saved['consoles']), ['10.23.0.3'])
        self.assertEqual([row['selected'] for row in self.service.snapshot()['consoles']], [True, False])

    def test_an_address_that_does_not_answer_or_is_not_trusted_never_replaces_the_selected_ps5(self):
        self.keyed_helpers()
        self.paired()
        before = self.store.load()
        with self.assertRaises(FlowError) as error:
            self.service.find({'host': '10.23.0.3'})
        self.assertEqual(error.exception.code, 'locked')
        self.offline_helper([False])
        with self.assertRaises(FlowError) as error:
            self.service.find({'host': '10.23.0.9'})
        self.assertEqual(error.exception.code, 'unreachable')
        self.assertEqual(self.store.load(), before)
        self.assertEqual([row['host'] for row in self.service.snapshot()['consoles']], ['10.23.0.2'])

    def test_a_saved_ps5_can_be_named(self):
        self.two_consoles()
        self.service.rename({'host': '10.23.0.2', 'name': '  Living   room '})
        self.service.rename({'host': '10.23.0.3', 'name': 'Bedroom'})
        saved = self.store.load()
        self.assertEqual((saved['name'], saved['consoles']['10.23.0.2']['name']), ('Bedroom', 'Living room'))
        self.assertEqual([row['name'] for row in self.service.snapshot()['consoles']], ['Bedroom', 'Living room'])
        # The names stay with their PS5s when another one is selected.
        self.service.find({'host': '10.23.0.2'})
        saved = self.store.load()
        self.assertEqual((saved['name'], saved['consoles']['10.23.0.3']['name']), ('Living room', 'Bedroom'))
        self.service.rename({'host': '10.23.0.2', 'name': ' '})
        self.assertNotIn('name', self.store.load())
        self.assertEqual(self.service.snapshot()['consoles'][0]['console_name'], 'Test')
        for values, code in (({'host': '10.23.0.2', 'name': 'x' * 41}, 'name'), ({'host': '10.23.0.2', 'name': 'a\nb'}, 'name'),
                             ({'host': '10.23.0.2', 'name': 7}, 'name'), ({'host': '10.23.0.9', 'name': 'x'}, 'console'),
                             ({'name': 'x'}, 'console'), ({'host': ['10.23.0.2'], 'name': 'x'}, 'console')):
            with self.subTest(values=values), self.assertRaises(FlowError) as error:
                self.service.rename(values)
            self.assertEqual(error.exception.code, code)

    def test_removing_one_saved_ps5_leaves_the_others(self):
        keys = self.two_consoles()
        self.service.saved['autostart'] = {'10.23.0.2': 'on', '10.23.0.3': 'off'}
        self.service.remove({'host': '10.23.0.2'})
        # The PS5 was asked to drop this computer's key; the connected one is untouched.
        self.assertEqual(FakeHelper.forgotten, [('10.23.0.2', keys['10.23.0.2'])])
        saved = self.store.load()
        self.assertNotIn('consoles', saved)
        self.assertEqual(saved['registrations'], {})
        self.assertEqual(saved['autostart'], {'10.23.0.3': 'off'})
        self.assertEqual((saved['host'], self.service.state['stage']), ('10.23.0.3', 'pair'))
        self.assertIsNotNone(self.service.helper)
        with self.assertRaises(FlowError) as error:
            self.service.remove({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'console')
        # Removing the selected one goes back to the Find step with nothing selected.
        self.service.remove({'host': '10.23.0.3'})
        self.assertEqual(FakeHelper.forgotten[-1], ('10.23.0.3', keys['10.23.0.3']))
        saved = self.store.load()
        for key in ('host', 'token', 'identity', 'registration', 'consoles'):
            self.assertNotIn(key, saved)
        state = self.service.snapshot()
        self.assertEqual((state['stage'], state['host'], state['consoles']), ('find', '', []))
        self.assertIsNone(self.service.helper)
        self.assertIn('removed', state['message'])

    def test_forgetting_everything_asks_each_saved_ps5_and_never_waits_for_one_that_is_off(self):
        keys = self.two_consoles()
        self.service.forget({})
        self.assertEqual(sorted(FakeHelper.forgotten), sorted(keys.items()))
        saved = self.store.load()
        for key in ('host', 'token', 'consoles', 'registrations'):
            self.assertNotIn(key, saved)
        self.assertEqual(self.service.snapshot()['consoles'], [])
        # PS5s that are off keep a key nothing uses; forgetting still finishes.
        self.two_consoles()
        FakeHelper.forgotten = []
        self.offline_helper([False])
        self.service.forget({})
        self.assertEqual(FakeHelper.forgotten, [])
        self.assertNotIn('host', self.store.load())
        self.assertIn('trust_forget', [event['operation'] for event in self.service.events])

    def test_saved_ps5s_read_from_the_state_folder_are_checked(self):
        self.store.save({'host': '10.23.0.2', 'token': 'd' * 64, 'consoles': {
            '8.8.8.8': {'token': 'e' * 64}, 'example.com': {}, '10.0.0.5': {'token': 'short', 'name': 'A\x00B', 'identity': 5},
            '10.0.0.6': 'not a record', '10.0.0.7': {'token': 'e' * 64, 'identity': 'f' * 64, 'name': '  Den  ', 'other': 1}}})
        created = []
        def factory(host, token=''):
            created.append(FakeHelper(host, token))
            return created[-1]
        service = Service(self.store, factory)
        self.assertEqual(service.saved['consoles'], {'10.0.0.5': {}, '10.0.0.7': {'token': 'e' * 64, 'identity': 'f' * 64, 'name': 'Den'}})
        self.assertEqual([(row['host'], row['name']) for row in service.snapshot()['consoles']],
                         [('10.23.0.2', ''), ('10.0.0.5', ''), ('10.0.0.7', 'Den')])
        service.find({'host': '10.0.0.7'})
        self.assertEqual(created[0].token, 'e' * 64)
        for broken in ('nope', ['10.0.0.7'], None):
            self.store.save({'consoles': broken})
            self.assertEqual(Service(self.store, FakeHelper).snapshot()['consoles'], [])

    def test_auto_start_is_set_through_payload_manager_and_remembered_for_that_ps5(self):
        manager = Mock()
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.PayloadManager', manager):
            for asked, answer, text in ((True, 'on', 'Auto-start is on'), (True, 'listed', 'Turn Autoload on'),
                                        (False, 'off', 'Auto-start is off')):
                manager.return_value.set_autostart.return_value = answer
                self.service.autostart({'host': '10.23.0.2', 'enabled': asked, 'manager_port': '9090'})
                manager.assert_called_with('10.23.0.2', 9090)
                manager.return_value.set_autostart.assert_called_with(asked, b'elf' if asked else None)
                state = self.service.snapshot()
                self.assertEqual((state['autostart'], state['host']), (answer, '10.23.0.2'))
                self.assertIn(text, state['message'])
                self.assertEqual(self.store.load()['autostart'], {'10.23.0.2': answer})
            self.assertEqual(self.store.load()['loader'], {'manager_port': 9090, 'loader_port': 9021})
            # What is shown is what Payload Manager said about the PS5 on screen, not another one.
            self.service.state['host'] = '10.23.0.3'
            self.assertIsNone(self.service.snapshot()['autostart'])
            manager.reset_mock()
            for values, code in (({'host': '10.23.0.2', 'enabled': 'yes'}, 'action'), ({'host': '10.23.0.2'}, 'action'),
                                 ({'host': '8.8.8.8', 'enabled': True}, 'address'),
                                 ({'host': '10.23.0.2', 'enabled': True, 'manager_port': '0'}, 'port')):
                with self.subTest(values=values), self.assertRaises(FlowError) as error:
                    self.service.autostart(values)
                self.assertEqual(error.exception.code, code)
            manager.assert_not_called()

    def test_auto_start_that_payload_manager_refused_changes_nothing_saved(self):
        manager = Mock()
        manager.return_value.set_autostart.side_effect = FlowError('autostart_unavailable', 'Payload Manager is not answering')
        with patch('orbit_play.service.loader.bundled_helper', return_value=b'elf'), \
                patch('orbit_play.service.loader.PayloadManager', manager):
            self.service._run('autostart', {'host': '10.23.0.2', 'enabled': True})
        state = self.service.snapshot()
        self.assertEqual((state['error'], state['autostart'], state['stage']), ('autostart_unavailable', None, 'find'))
        self.assertNotIn('autostart', self.store.load())

    def test_the_new_actions_start_like_the_others(self):
        for action in ('rename', 'remove'):
            self.service.start(action, {'host': '10.23.0.9'})
            for _ in range(200):
                if not self.service.snapshot()['busy']:
                    break
                time.sleep(.01)
            self.assertEqual(self.service.snapshot()['error'], 'console')
        with self.assertRaises(FlowError) as error:
            self.service.start('select', {})
        self.assertEqual(error.exception.code, 'action')

    # Start a game from the app, and turn the PS5 off when done.

    def stream(self, code="print('ORBIT_PLAY_CONNECTED',flush=True)"):
        """A stand-in for the streaming engine: reads its request, then runs code."""
        return patch('orbit_play.service.engine_command',
                     return_value=[sys.executable, '-c', 'import sys,json,time; request=json.loads(sys.stdin.readline()); ' + code])

    def wait_for(self, done):
        deadline = time.monotonic() + 3
        while not done() and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertTrue(done())

    def test_the_connected_ps5s_games_are_listed_by_name_and_checked(self):
        FakeHelper.games = [{'id': 'PPSA02222', 'name': 'zebra', 'platform': 'ps5'}, {'id': 'CUSA00001', 'name': 'Alpha\n game', 'platform': 'ps4'},
                            {'id': 'PPSA02222', 'name': 'listed twice'}, {'id': 'ppsa05555', 'name': 'not a title ID'}, 'not a record',
                            {'id': 'PPSA03333', 'name': 7, 'platform': 'other'}, {'id': 'PPSA04444', 'name': 'x' * 500}]
        self.trusted()
        self.assertEqual(self.service.snapshot()['games'], [
            {'id': 'CUSA00001', 'name': 'Alpha game', 'platform': 'ps4'}, {'id': 'PPSA03333', 'name': 'PPSA03333', 'platform': ''},
            {'id': 'PPSA04444', 'name': 'x' * 128, 'platform': ''}, {'id': 'PPSA02222', 'name': 'zebra', 'platform': 'ps5'}])
        # Asked for once per connection, not at every check of the console.
        self.service.refresh()
        self.assertEqual(self.service.helper.calls.count(('GET', '/v1/games')), 1)
        # Another console, or the same one found again, is asked again; one that gives no list has none.
        for answer in (None, {'not': 'a list'}):
            FakeHelper.games = answer
            self.service.find({'host': '10.23.0.2'})
            self.assertEqual(self.service.snapshot()['games'], [])
        original = FakeHelper.request
        def refusing(helper, method, path, **kwargs):
            if path == '/v1/games':
                raise FlowError('helper', 'no list')
            return original(helper, method, path, **kwargs)
        with patch.object(FakeHelper, 'request', refusing):
            self.service.find({'host': '10.23.0.2'})
        self.assertEqual((self.service.snapshot()['games'], self.service.state['stage']), ([], 'pair'))

    def test_the_game_to_start_in_is_chosen_from_the_list_and_kept_with_its_ps5(self):
        with self.assertRaises(FlowError) as error:
            self.service.game({'id': 'PPSA02222'})
        self.assertEqual(error.exception.code, 'state')
        FakeHelper.games = [{'id': 'PPSA02222', 'name': 'Zebra', 'platform': 'ps5'}]
        keys = self.keyed_helpers()
        self.paired()
        self.assertEqual(self.service.snapshot()['game'], '')
        self.service.game({'id': 'PPSA02222'})
        self.assertEqual((self.store.load()['game'], self.service.snapshot()['game']), ('PPSA02222', 'PPSA02222'))
        for wrong in ('PPSA09999', 'ppsa02222', 7, None, ['PPSA02222']):
            with self.subTest(wrong=wrong), self.assertRaises(FlowError) as error:
                self.service.game({'id': wrong})
            self.assertEqual(error.exception.code, 'game')
        self.assertEqual(self.store.load()['game'], 'PPSA02222')
        # Another PS5 has its own choice; this one's comes back with it.
        with self.assertRaises(FlowError):
            self.service.find({'host': '10.23.0.3'})
        self.service.trust({'code': '123456'})
        self.assertEqual((self.service.snapshot()['game'], self.store.load()['consoles']['10.23.0.2']['game']), ('', 'PPSA02222'))
        self.service.find({'host': '10.23.0.2'})
        self.assertEqual(self.service.snapshot()['game'], 'PPSA02222')
        self.service.game({'id': ''})
        self.assertNotIn('game', self.store.load())
        self.assertEqual(self.service.helper.token, keys['10.23.0.2'])

    def test_the_chosen_game_starts_once_when_the_stream_opens(self):
        FakeHelper.games = [{'id': 'PPSA02222', 'name': 'Zebra', 'platform': 'ps5'}]
        self.paired()
        with self.stream():
            self.service.play({})
        self.assertEqual(FakeHelper.started, [])   # nothing chosen: the PS5's home screen
        self.service.game({'id': 'PPSA02222'})
        with self.stream("print('ORBIT_PLAY_CONNECTED',flush=True); time.sleep(.2)"):
            self.service.play({})
        self.wait_for(lambda: FakeHelper.started)
        self.assertEqual(FakeHelper.started, [('10.23.0.2', 'PPSA02222')])
        self.wait_for(lambda: any(event['operation'] == 'game' for event in self.service.events))
        self.assertEqual([event['result'] for event in self.service.events if event['operation'] == 'game'], ['started'])
        self.assertEqual(self.service.state['stage'], 'ready')
        # A stream that never opens starts nothing; nor does a game the PS5 no longer lists.
        with self.stream("print('ORBIT_PLAY_QUIT:4',flush=True); sys.exit(2)"), self.assertRaises(FlowError):
            self.service.play({})
        FakeHelper.games = []
        self.service.find({'host': '10.23.0.2'})
        with self.stream():
            self.service.play({})
        time.sleep(.1)
        self.assertEqual(len(FakeHelper.started), 1)

    def test_a_game_the_ps5_cannot_start_leaves_the_stream_open(self):
        FakeHelper.games = [{'id': 'PPSA02222', 'name': 'Zebra', 'platform': 'ps5'}]
        self.paired()
        self.service.game({'id': 'PPSA02222'})
        helper, messages = self.service.helper, []
        original = helper.request
        def request(method, path, **kwargs):
            if path.endswith('/launch'):
                raise FlowError('game_failed', 'The PS5 could not start that game.')
            if path == '/v1/session/end':
                messages.append(self.service.state['message'])
            return original(method, path, **kwargs)
        helper.request = request
        with self.stream("print('ORBIT_PLAY_CONNECTED',flush=True); time.sleep(.4)"):
            self.service.play({})
        self.assertIn('could not start the chosen game', messages[0])
        self.assertIn({'operation': 'game', 'result': 'failed', 'code': 'game_failed'},
                      [{k: v for k, v in event.items() if k != 'seconds'} for event in self.service.events])
        self.assertEqual(self.service.state['stage'], 'ready')

    def test_the_ps5_is_turned_off_after_playing_only_when_that_was_chosen(self):
        self.paired()
        with self.stream():
            self.service.play({})
        self.assertEqual((FakeHelper.turned_off, self.service.state['stage']), ([], 'ready'))
        self.service.settings({'power_off': True})
        # A stream that never opened is not "done playing".
        with self.stream("print('ORBIT_PLAY_QUIT:4',flush=True); sys.exit(2)"), self.assertRaises(FlowError):
            self.service.play({})
        self.assertEqual(FakeHelper.turned_off, [])
        helper = self.service.helper
        with self.stream():
            self.service.play({})
        self.assertEqual(FakeHelper.turned_off, ['10.23.0.2'])
        # The lease was given back first: the helper refuses to turn off under a stream.
        self.assertLess(helper.calls.index(('POST', '/v1/session/end')), helper.calls.index(('POST', '/v1/power/off')))
        state = self.service.snapshot()
        self.assertEqual((state['stage'], state['message']), ('find', 'Stream ended. Your PS5 is turning off.'))
        self.assertIsNone(self.service.helper)
        self.assertIn({'operation': 'power_off', 'result': 'asked'}, [{k: e[k] for k in ('operation', 'result')} for e in self.service.events])

    def test_stop_is_also_done_playing_and_a_ps5_that_stays_on_is_reported(self):
        self.paired()
        self.service.settings({'power_off': True})
        def stop_once_playing():
            # Stop after the stream opens, however long the fake engine takes to start.
            deadline = time.monotonic() + 20
            while self.service.snapshot()['stage'] != 'playing' and time.monotonic() < deadline:
                time.sleep(.01)
            self.service.cancel.set()
        stopper = threading.Thread(target=stop_once_playing, daemon=True)
        stopper.start()
        try:
            with self.stream("print('ORBIT_PLAY_CONNECTED',flush=True); time.sleep(30)"):
                self.service.play({})
        finally:
            stopper.join(25); self.service.cancel.clear()
        self.assertEqual(FakeHelper.turned_off, ['10.23.0.2'])
        self.assertEqual(self.service.state['message'], 'Stopped. Your PS5 is turning off.')
        # Stop before the stream opened leaves the PS5 on. (Finding it again needs no code.)
        self.service.find({'host': '10.23.0.2'})
        timer = threading.Timer(.3, self.service.cancel.set)
        timer.start()
        try:
            with self.stream("time.sleep(30)"), self.assertRaises(FlowError) as error:
                self.service.play({})
        finally:
            timer.cancel(); timer.join(); self.service.cancel.clear()
        self.assertEqual((error.exception.code, FakeHelper.turned_off), ('cancelled', ['10.23.0.2']))
        # The PS5 refusing: said plainly, and the console stays connected.
        original = self.service.helper.request
        def request(method, path, **kwargs):
            if path == '/v1/power/off':
                raise FlowError('power_failed', 'The PS5 could not be turned off from here.')
            return original(method, path, **kwargs)
        self.service.helper.request = request
        with self.stream():
            self.service.play({})
        state = self.service.snapshot()
        self.assertEqual(state['stage'], 'ready')
        self.assertIn('could not be turned off from here', state['message'])
        self.assertIsNotNone(self.service.helper)

    # A shortcut that goes straight into a stream (--play).

    def test_a_shortcut_finds_the_saved_ps5_plays_and_then_lets_the_app_close(self):
        FakeHelper.games = [{'id': 'PPSA02222', 'name': 'Zebra', 'platform': 'ps5'}, {'id': 'PPSA03333', 'name': 'Yak', 'platform': 'ps5'}]
        self.paired()
        self.service.rename({'host': '10.23.0.2', 'name': 'Living room'})
        self.service.game({'id': 'PPSA03333'})
        closed = self.service.after_shortcut = Mock()
        for console in ('', '10.23.0.2', 'living ROOM', ' Test '):   # the last one used, its address, its names
            with self.subTest(console=console):
                self.service.change({})   # as when the app has just started
                closed.reset_mock()
                with self.stream():
                    self.service.shortcut({'console': console})
                closed.assert_called_once_with()
                self.assertEqual(self.service.state['stage'], 'ready')
        self.wait_for(lambda: len(FakeHelper.started) == 4)
        self.assertEqual(set(FakeHelper.started), {('10.23.0.2', 'PPSA03333')})   # the saved choice of game
        # A shortcut's own game and turn-off, for that play only.
        FakeHelper.started.clear()
        with self.stream("print('ORBIT_PLAY_CONNECTED',flush=True); time.sleep(.2)"):
            self.service.shortcut({'console': '', 'game': 'PPSA02222', 'power_off': True})
        self.wait_for(lambda: FakeHelper.started)
        self.assertEqual((FakeHelper.started, FakeHelper.turned_off), ([('10.23.0.2', 'PPSA02222')], ['10.23.0.2']))
        self.assertEqual(closed.call_count, 2)
        self.service.find({'host': '10.23.0.2'})
        with self.stream():
            self.service.play({})
        self.wait_for(lambda: len(FakeHelper.started) == 2)
        self.assertEqual((FakeHelper.started[-1], FakeHelper.turned_off), (('10.23.0.2', 'PPSA03333'), ['10.23.0.2']))

    def test_a_shortcut_that_needs_the_user_first_stays_open_and_says_why(self):
        closed = self.service.after_shortcut = Mock()
        def refused(values, code, text):
            with patch.object(self.service, '_stream') as stream, self.assertRaises(FlowError) as error:
                self.service.shortcut(values)
            self.assertEqual(error.exception.code, code)
            self.assertIn(text, str(error.exception))
            stream.assert_not_called()
            closed.assert_not_called()
        refused({'console': ''}, 'shortcut', 'No PS5 is saved')
        FakeHelper.games = [{'id': 'PPSA02222', 'name': 'Zebra', 'platform': 'ps5'}]
        self.keyed_helpers()
        self.trusted()
        refused({'console': ''}, 'shortcut', 'not paired')
        with patch.object(self.service, '_register', return_value=json.dumps(self.registration())):
            self.service.pair({})
        refused({'console': 'Bedroom'}, 'shortcut', 'No saved PS5 is called “Bedroom”')
        refused({'console': '10.23.0.9'}, 'shortcut', 'No saved PS5 is called')
        refused({'console': '', 'game': 'PPSA09999'}, 'game', 'not installed')
        self.assertIsNone(self.service.game_once)
        # Two consoles with one name: the address tells them apart.
        with self.assertRaises(FlowError):
            self.service.find({'host': '10.23.0.3'})
        self.service.trust({'code': '123456'})
        for host in ('10.23.0.2', '10.23.0.3'):
            self.service.rename({'host': host, 'name': 'PS5'})
        refused({'console': 'ps5'}, 'shortcut', 'More than one saved PS5')
        # A stream that fails leaves the app open with its error.
        self.service.find({'host': '10.23.0.2'})
        with self.stream("print('ORBIT_PLAY_QUIT:4',flush=True); sys.exit(2)"), self.assertRaises(FlowError) as error:
            self.service.shortcut({'console': '10.23.0.2', 'game': 'PPSA02222', 'power_off': True})
        self.assertEqual(error.exception.code, 'stream_failed')
        closed.assert_not_called()
        self.assertEqual((self.service.game_once, self.service.power_off_once, FakeHelper.turned_off), (None, False, []))

    def test_the_shortcut_options_only_go_with_play(self):
        for arguments in (['--game', 'PPSA02222'], ['--power-off']):
            result = subprocess.run([sys.executable, '-m', 'orbit_play', '--headless', '--no-open', *arguments],
                                    cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 2)
            self.assertIn('go with --play', result.stderr)

    def test_old_helper_blocks_connection_before_account_reads(self):
        helper = FakeHelper('10.23.0.2', 'a' * 64)
        helper.version = '0.0.0-beta.1'
        self.service.helper_factory = lambda host, token: helper
        with self.assertRaises(FlowError) as error:
            self.service.find({'host': helper.host})
        self.assertEqual(error.exception.code, 'version_mismatch')
        self.assertIn('Replace helper on PS5', str(error.exception))
        self.assertEqual(helper.calls, [('GET', '/v1/health')])
        self.assertEqual(self.service.diagnostics()['helper_version'], helper.version)
        self.assertEqual(self.service.snapshot()['version'], __version__)
        self.assertFalse(self.service.snapshot()['can_prepare'])
        self.assertEqual(self.store.load(), {})
        with patch.object(helper, 'unlock') as unlock, self.assertRaises(FlowError):
            self.service.trust({'code': '123456'})
        unlock.assert_not_called()

    def test_unknown_helper_version_is_not_exported_or_trusted(self):
        self.trusted()
        for value in (None, 1, 'private user at private address', '1.' * 100):
            self.service.helper.version = value
            with self.subTest(version=value), self.assertRaises(FlowError) as error:
                self.service.refresh()
            self.assertEqual(error.exception.code, 'version_mismatch')
            self.assertIsNone(self.service.diagnostics()['helper_version'])
            self.assertIsNone(self.service.snapshot()['user'])
            self.assertNotIn('private', json.dumps(self.service.diagnostics()))
        self.service.change({})
        self.assertIsNone(self.service.snapshot()['helper_version'])

    def test_version_change_blocks_review_and_confirmed_preparation(self):
        self.trusted()
        helper = self.service.helper
        original = helper.request
        def request(method, path, **kwargs):
            if path == '/v1/prepare':
                self.assertEqual(method, 'GET', 'Version mismatch must never write')
                return dict(helper.user, proof='b' * 64, new_identity=False)
            return original(method, path, **kwargs)
        helper.request = request
        self.service.review({})
        helper.version = '99.0.0'
        helper.calls.clear()
        with self.assertRaises(FlowError) as error:
            self.service.prepare({'confirmed': True})
        self.assertEqual(error.exception.code, 'version_mismatch')
        self.assertIsNone(self.service.preview)
        self.assertEqual(helper.calls, [('GET', '/v1/health')])
        with self.assertRaises(FlowError):
            self.service.review({})
        self.assertTrue(all(path == '/v1/health' for _, path in helper.calls))

    def test_earlier_protocols_are_rejected(self):
        self.trusted()
        for protocol in (1, 2):
            self.service.helper.protocol = protocol
            with self.assertRaises(FlowError) as error:
                self.service.refresh()
            self.assertEqual(error.exception.code, 'protocol')
            self.assertFalse(self.service.snapshot()['can_prepare'])

    def test_firmware_is_reported_and_tested_firmware_is_flagged(self):
        self.trusted()
        state = self.service.snapshot()
        self.assertEqual((state['firmware'], state['firmware_tested']), ('13.60', True))
        self.assertEqual(self.service.diagnostics()['firmware'], '13.60')
        self.service.helper.firmware = '12.40'
        self.service.refresh()
        self.assertEqual((self.service.snapshot()['firmware'], self.service.snapshot()['firmware_tested']), ('12.40', False))
        for invalid in ('<b>13.60</b>', '1360', None, 13.6):
            self.service.helper.firmware = invalid
            self.service.refresh()
            self.assertIsNone(self.service.snapshot()['firmware'])

    def test_untested_firmware_explains_rejections_and_restart_after_setup(self):
        self.trusted()
        self.assertIn('Check Remote Play availability', self.service._rejection_hint())
        self.service.live_repair = False
        self.assertIn('could not prepare the live connection', self.service._rejection_hint())
        self.service.live_repair = None
        self.service.helper.firmware = '12.40'
        self.service.refresh()
        hint = self.service._rejection_hint()
        self.assertIn('Restart the PS5', hint)
        self.assertNotIn('13.60', hint)

    def test_not_signed_in_rejection_points_at_enable_remote_play(self):
        self.trusted()
        # 0x80108b03 means the console wants Remote Play turned on for the
        # profile; the hint says so on any firmware, before the restart advice.
        for firmware in ('13.60', '12.40'):
            self.service.helper.firmware = firmware
            self.service.refresh()
            hint = self.service._rejection_hint(0x80108b03)
            self.assertIn('System → Remote Play', hint)
            self.assertIn('Enable Remote Play', hint)
            self.assertNotIn('Restart the PS5', hint)

    def test_live_repair_outcome_is_recorded(self):
        self.paired();self.service.helper.live_repair=False
        with patch.object(self.service,'_stream'):
            self.service.play({})
        self.assertIs(self.service.live_repair, False)
        self.assertIn({'operation':'helper_live_session','result':'skipped'},
                      [{k:e[k] for k in ('operation','result')} for e in self.service.diagnostics()['events']])

    def test_the_permission_alone_on_other_firmware_is_recorded_as_such(self):
        self.paired();helper=self.service.helper;helper.firmware='12.70';original=helper.request
        def request(method,path,**kwargs):
            result=original(method,path,**kwargs)
            if (method,path)==('POST','/v1/session'):result['live_mode']='permission'
            return result
        helper.request=request
        with patch.object(self.service,'_stream'):
            self.service.play({})
        self.assertIs(self.service.live_repair, True)
        events=[{k:e[k] for k in ('operation','result')} for e in self.service.diagnostics()['events']]
        self.assertIn({'operation':'helper_live_session','result':'permission'},events)
        self.assertNotIn({'operation':'helper_live_session','result':'repaired'},events)
        # Firmware other than the tested one still gets the restart advice when a stream is rejected.
        self.assertIn('Restart the PS5',self.service._rejection_hint())

    def test_setup_disabled_blocks_stale_confirmation_but_allows_restore_review(self):
        self.trusted()
        helper=self.service.helper
        original=helper.request
        def request(method,path,**kwargs):
            if path in ('/v1/prepare','/v1/restore'):
                self.assertEqual(method,'GET')
                return dict(helper.user,proof='b'*64,new_identity=False)
            return original(method,path,**kwargs)
        helper.request=request
        self.service.review({})
        helper.setup_available=False
        with self.assertRaises(FlowError) as error:
            self.service.prepare({'confirmed':True})
        self.assertEqual(error.exception.code,'setup_unavailable')
        self.assertIsNone(self.service.preview)
        self.assertFalse(self.service.snapshot()['can_prepare'])
        self.assertTrue(self.service.snapshot()['can_restore'])
        self.service.review({'kind':'restore'})
        self.assertEqual(self.service.preview['kind'],'restore')
        helper.user['activated']=False
        self.service._run('find',{'host':helper.host})
        self.service.helper.setup_available=False
        self.service.helper.user['activated']=False
        self.service._run('trust',{'code':'123456'})
        self.assertEqual(self.service.snapshot()['stage'],'setup_unavailable')

    def test_switch_user_keeps_separate_registrations(self):
        self.trusted()
        registration = self.registration()
        with patch.object(self.service,"_register",return_value=json.dumps(registration)):
            self.service.pair({})
        self.service.helper.user["user_id"] = 2
        self.service.refresh()
        self.assertEqual(self.service.state["stage"], "pair")
        self.assertIsNone(self.service.saved["registration"])
        self.service.helper.user["user_id"] = 1
        self.service.refresh()
        self.assertEqual(self.service.state["stage"], "ready")
        self.assertEqual(self.service.saved["registration"],registration)

    def test_user_switch_prevents_stale_stream(self):
        self.trusted()
        self.service.saved["registration"] = self.registration()
        self.service.helper.user["user_id"] = 2
        with patch("orbit_play.service.subprocess.Popen") as process, self.assertRaises(FlowError):
            self.service.play({})
        process.assert_not_called()

    def test_pairing_requires_trust(self):
        with self.assertRaises(FlowError):
            self.service.pair({})

    def test_unactivated_user_has_no_writes(self):
        self.trusted()
        self.service.helper.user.update(activated=False,account_id="AAAAAAAAAAA=")
        self.service.helper.calls.clear()
        with self.assertRaises(FlowError) as result:
            self.service.pair({})
        self.assertEqual(result.exception.code,"activation_required")
        self.assertTrue(all(method=="GET" for method,_ in self.service.helper.calls))

    def test_registration_timeout_saves_no_keys(self):
        self.trusted()
        with patch.object(self.service,"_register",side_effect=FlowError("pair_timeout","Timed out")), self.assertRaises(FlowError):
            self.service.pair({})
        self.assertFalse(self.store.load()["registration"])

    def test_pair_worker_errors_distinguish_engine_from_registration_and_redact(self):
        for marker, code in [('ORBIT_PLAY_REGISTRATION_FAILED', 'pair_failed'),
                             ('ORBIT_PLAY_ENGINE_ERROR', 'engine'), ('unknown', 'engine')]:
            process = Mock(returncode=1)
            process.communicate.return_value = ('private-registration-key', 'private-native-output\n' + marker + '\n')
            process.poll.return_value = 1
            with patch('orbit_play.service.subprocess.Popen', return_value=process), self.assertRaises(FlowError) as result:
                self.service._register({'action': 'register'})
            self.assertEqual(result.exception.code, code)
            self.assertNotIn('private', str(result.exception))
            self.assertNotIn('private', json.dumps(self.service.diagnostics()))
            process.stderr.close.assert_called_once()

    def test_pair_failure_waits_for_native_result_before_cancelling(self):
        self.trusted()
        helper = self.service.helper
        original = helper.request
        count = 0
        cancelled = False
        def request(method, path, **kwargs):
            nonlocal count, cancelled
            if path == '/v1/diagnostics':
                count += 1
                return {'pair_state': 6 if cancelled else 2 if count == 1 else 4,
                        'native_code': 0 if cancelled or count == 1 else -2130964415,
                        'private': 'private-response'}
            if path == '/v1/cancel':
                cancelled = True
            return original(method, path, **kwargs)
        helper.request = request
        with patch.object(self.service, '_register', side_effect=FlowError('pair_failed', 'Pair failed')):
            self.service._run('pair', {})
        failed = [event for event in self.service.events if event['operation'] == 'pair']
        self.assertEqual(failed[-1]['native_code'], -2130964415)
        self.assertTrue(cancelled)
        self.assertFalse(self.store.load()['registration'])
        self.assertNotIn('private', json.dumps(self.service.diagnostics()))

    def test_registration_protocol_numbers_are_validated_before_export(self):
        process = Mock(returncode=1)
        process.communicate.return_value = ('', '\n'.join([
            'ORBIT_PLAY_REGISTRATION_HTTP:403', 'ORBIT_PLAY_REGISTRATION_REASON:80108b03',
            'ORBIT_PLAY_REGISTRATION_HTTP:403 private', 'ORBIT_PLAY_REGISTRATION_REASON:private',
            'ORBIT_PLAY_REGISTRATION_FAILED']))
        process.poll.return_value = 1
        with patch('orbit_play.service.subprocess.Popen', return_value=process), self.assertRaises(FlowError):
            self.service._register({'action': 'register'})
        self.assertEqual([(e['operation'], e.get('native_code')) for e in self.service.events],
                         [('engine_pair_http', 403), ('engine_pair_reason', 0x80108b03),
                          ('engine_pair', None)])
        self.assertNotIn('private', json.dumps(self.service.diagnostics()))

    def test_failed_diagnostic_read_preserves_original_error_and_cancels(self):
        self.trusted()
        with patch.object(self.service, '_register', side_effect=FlowError('pair_failed', 'Pair failed')), self.assertRaises(FlowError) as result:
            self.service.pair({})
        self.assertEqual(result.exception.code, 'pair_failed')
        self.assertIn(('POST', '/v1/cancel'), self.service.helper.calls)

    def test_events_are_kept_for_the_next_run(self):
        self.trusted()
        with patch.object(self.service, '_register', side_effect=FlowError('pair_failed', 'Pair failed')):
            self.service._run('pair', {})
        self.assertEqual(self.service.diagnostics()['earlier_events'], [])
        with patch('orbit_play.service.__version__', '0.8.0'):
            later = Service(self.store, FakeHelper, clock=lambda: 1800000000)
        report = later.diagnostics()
        self.assertEqual(report['events'], [])
        self.assertEqual(report['started_at'], 1800000000)
        earlier = report['earlier_events']
        self.assertEqual({k: v for k, v in earlier[0].items() if k != 'time'},
                         {'operation': 'app', 'result': 'started', 'version': __version__})
        failed = [event for event in earlier if event['operation'] == 'pair']
        self.assertEqual({k: v for k, v in failed[-1].items() if k != 'time'},
                         {'operation': 'pair', 'result': 'failed', 'code': 'pair_failed'})
        self.assertTrue(all(type(event['time']) is int and 'seconds' not in event for event in earlier))
        # The next run after that sees both earlier starts, in order.
        third = Service(self.store, FakeHelper).diagnostics()['earlier_events']
        self.assertEqual([event.get('version') for event in third if event['operation'] == 'app'], [__version__, '0.8.0'])
        for secret in ('10.23.0.2', 'a' * 64, 'd' * 64, 'Test user', '123456'):
            self.assertNotIn(secret, (self.store.path / 'events.log').read_text())

    def test_saved_events_are_checked_before_export(self):
        lines = [
            {'time': 1800000000, 'operation': 'play', 'result': 'failed', 'code': 'connect_timeout', 'native_code': -5,
             'registry_key': 7, 'preparation_step': 3, 'private': 'private-field', 'seconds': 4},
            {'time': 1800000001, 'operation': 'play', 'result': 'failed', 'code': 'private code', 'native_code': 2 ** 40,
             'registry_key': -1, 'preparation_step': 11, 'version': 'private-version'},
            {'time': 1800000002, 'operation': 'private operation', 'result': 'ok'},
            {'time': 1800000003, 'operation': 'play', 'result': 'private\nresult'},
            {'time': 'private-time', 'operation': 'play', 'result': 'ok'},
            {'time': True, 'operation': 'play', 'result': 'ok'},
            {'time': 10 ** 12, 'operation': 'play', 'result': 'ok'},
            {'operation': 'play', 'result': 'ok'},
            {'time': 1800000004, 'operation': ['private'], 'result': {'private': 1}},
            ['private-list'], 'private-text', 7, None,
        ]
        text = ''.join(json.dumps(line) + '\n' for line in lines) + 'private not json\n' + '[' * 100000 + '\n\xff\xfe\n'
        (self.store.path / 'events.log').write_bytes(text.encode('latin-1'))
        report = Service(self.store, FakeHelper).diagnostics()
        self.assertEqual(report['earlier_events'], [
            {'time': 1800000000, 'operation': 'play', 'result': 'failed', 'native_code': -5, 'registry_key': 7,
             'preparation_step': 3, 'code': 'connect_timeout'},
            {'time': 1800000001, 'operation': 'play', 'result': 'failed'}])
        self.assertNotIn('private', json.dumps(report))

    def test_only_the_latest_earlier_events_are_exported(self):
        for moment in range(450):
            self.store.append_event({'time': moment, 'operation': 'play', 'result': 'ok'})
        earlier = Service(self.store, FakeHelper).diagnostics()['earlier_events']
        self.assertEqual(len(earlier), 400)
        self.assertEqual(earlier[-1]['time'], 449)

    def test_an_event_log_that_cannot_be_written_never_stops_an_action(self):
        (self.store.path / 'events.log').unlink()
        (self.store.path / 'events.log').mkdir()
        self.service.record('stream', 'quit', 11)
        self.service._run('find', {'host': '10.23.0.2'})
        self.assertEqual(self.service.snapshot()['stage'], 'trust')
        self.assertEqual([dict(event, seconds=0) for event in self.service.diagnostics()['events']],
                         [{'seconds': 0, 'operation': 'stream', 'result': 'quit', 'native_code': 11},
                          {'seconds': 0, 'operation': 'find', 'result': 'failed', 'code': 'locked'}])
        self.assertEqual(Service(self.store, FakeHelper).diagnostics()['earlier_events'], [])

    def test_helper_log_is_exported_in_the_shape_the_helper_writes(self):
        kept = ['[1800000000] started 0.8.0 on firmware 13.60',
                '[1800000050] stream started (live repair on, 412 ms)',
                '[1800000090] stream could not start (step 3, code -5, 20 ms) (settings not restored)',
                '[1800000100] stream ended after 50 s: the computer stopped answering']
        FakeHelper.log = '\n'.join([
            kept[0], '[1800000010] private address 10.23.0.2', '[1800000020] private key ' + 'a' * 33, kept[1],
            '[1800000030] private "quoted" text', 'private line without a time', '[1800000040] ' + 'private ' * 30,
            '[18000000400000] private time', '[1800000045] private \u00e9', '', kept[2], kept[3]]) + '\n'
        self.addCleanup(setattr, FakeHelper, 'log', None)
        self.assertEqual(self.service.diagnostics()['helper_log'], [])
        with self.assertRaises(FlowError):
            self.service.find({'host': '10.23.0.2'})
        self.assertEqual(self.service.diagnostics()['helper_log'], [])
        self.service.trust({'code': '123456'})
        calls = list(self.service.helper.calls)
        report = self.service.diagnostics()
        self.assertEqual(report['helper_log'], kept)
        self.assertNotIn('private', json.dumps(report))
        # Read over its own connection, so a stream's requests are never held up behind it.
        self.assertEqual(self.service.helper.calls, calls)
        FakeHelper.log = '\n'.join(f'[{1800000000 + number}] stream ended by the computer after {number} s'
                                    for number in range(700))
        log = self.service.diagnostics()['helper_log']
        self.assertEqual(len(log), 600)
        self.assertEqual(log[-1], '[1800000699] stream ended by the computer after 699 s')

    def test_diagnostics_are_saved_when_the_helper_log_cannot_be_read(self):
        self.trusted()
        self.addCleanup(setattr, FakeHelper, 'log', None)
        for answer in (['private'], {'private': 'private'}, 7, None):
            FakeHelper.log = answer
            report = self.service.diagnostics()
            self.assertEqual(report['helper_log'], [])
            self.assertNotIn('private', json.dumps(report))
        for failure in (FlowError('unreachable', 'private'), OSError('private'), ValueError('private')):
            with patch.object(FakeHelper, 'request', side_effect=failure):
                report = self.service.diagnostics()
            self.assertEqual(report['helper_log'], [])
            self.assertEqual(report['helper_version'], __version__)
            self.assertNotIn('private', json.dumps(report))
        # A helper of another version is asked nothing: its routes may differ.
        FakeHelper.log = '[1800000000] started 0.8.0 on firmware 13.60'
        self.assertEqual(len(self.service.diagnostics()['helper_log']), 1)
        self.service.helper_version = '0.0.1'
        self.assertEqual(self.service.diagnostics()['helper_log'], [])

    def test_identity_validation(self):
        for user in [{}, {"account_id":"invalid", "user_id":1}, {"account_id":"AAAAAAAAAAA=", "user_id":"oops"}]:
            with self.assertRaises(FlowError): identity(user)

    def test_saved_state_refuses_symlinks(self):
        link = Path(self.temp.name)/"console.json"
        link.symlink_to(Path(self.temp.name)/"elsewhere")
        with self.assertRaises(OSError): self.store.load()


    def paired(self):
        self.trusted()
        with patch.object(self.service,"_register",return_value=json.dumps(self.registration())):
            self.service.pair({})

    def test_settings_persist_through_refresh_and_forget(self):
        self.trusted()
        prefs={"resolution":1080,"fps":30,"bitrate":15000,"reconnect":False}
        self.service.settings(prefs);self.service.refresh()
        self.assertEqual(self.store.load()["settings"],defaults()|prefs)
        self.service.forget({})
        self.assertEqual(Service(self.store).snapshot()["settings"],defaults()|prefs)
        self.assertNotIn("token",self.store.load())

    def test_invalid_settings_do_not_write(self):
        for prefs in [{"resolution":True},{"fps":24},{"bitrate":50001},{"reconnect":"yes"},{"command":"unsafe"}]:
            with self.subTest(prefs=prefs), self.assertRaises(FlowError):
                self.service.settings(prefs)
        self.assertEqual(self.store.load(),{})

    def test_cancelled_pair_never_saves_registration(self):
        self.trusted()
        def cancelled(payload):
            self.service.cancel.set()
            return json.dumps(self.registration())
        with patch.object(self.service,"_register",side_effect=cancelled),self.assertRaises(FlowError) as e:
            self.service.pair({})
        self.assertEqual(e.exception.code,"cancelled")
        self.assertFalse(self.store.load()["registration"])

    def test_reconnect_is_bounded_and_revalidates_user(self):
        self.paired()
        with patch.object(self.service,"_stream",side_effect=FlowError("disconnected","lost")) as stream, patch.object(self.service.cancel,"wait"):
            with self.assertRaises(FlowError):self.service.play({})
            self.assertEqual(stream.call_count,4)
        def switch_user():
            self.service.helper.user["user_id"]=2
            raise FlowError("disconnected","lost")
        with patch.object(self.service,"_stream",side_effect=switch_user) as stream, patch.object(self.service.cancel,"wait"):
            with self.assertRaises(FlowError) as e:self.service.play({})
            self.assertEqual(e.exception.code,"user_changed")
            self.assertEqual(stream.call_count,1)

    def test_normal_stop_or_rejected_stream_does_not_reconnect(self):
        self.paired()
        for reason in (None,"shutdown","stream_failed","cancelled"):
            with patch.object(self.service,"_stream",side_effect=FlowError(reason,"stopped") if reason else None) as stream:
                if reason:
                    with self.assertRaises(FlowError):self.service.play({})
                else:self.service.play({})
                self.assertEqual(stream.call_count,1)

    def test_stop_during_backoff_and_disabled_reconnect(self):
        self.paired()
        self.service.preferences["reconnect"]=False
        with patch.object(self.service,"_stream",side_effect=FlowError("disconnected","lost")) as stream:
            with self.assertRaises(FlowError):self.service.play({})
            self.assertEqual(stream.call_count,1)
        self.service.preferences["reconnect"]=True
        with patch.object(self.service,"_stream",side_effect=FlowError("disconnected","lost")) as stream, patch.object(self.service.cancel,"wait",side_effect=lambda _: self.service.cancel.set()):
            with self.assertRaises(FlowError) as e:self.service.play({})
            self.assertEqual(e.exception.code,"cancelled")
            self.assertEqual(stream.call_count,1)

    def test_review_confirmation_and_identity_match_required(self):
        self.trusted();self.service.protocol=3
        original=self.service.helper.request
        writes=[]
        def request(method,path,code=None,proof=None):
            if path=="/v1/prepare":
                if method=="POST":writes.append(proof);return {}
                return dict(self.service.helper.user,proof="b"*64,new_identity=False)
            return original(method,path,code)
        self.service.helper.request=request
        with self.assertRaises(FlowError):self.service.prepare({"confirmed":True})
        self.service.review({})
        self.assertNotIn("b"*64,json.dumps(self.service.snapshot()))
        with self.assertRaises(FlowError):self.service.prepare({"confirmed":False})
        self.assertEqual(writes,[])
        self.service.review({});self.service.helper.user["user_id"]=2
        with self.assertRaises(FlowError):self.service.prepare({"confirmed":True})
        self.assertEqual(writes,[])
        self.service.review({});self.service.prepare({"confirmed":True})
        self.assertEqual(writes,["b"*64])
        with self.assertRaises(FlowError):self.service.prepare({"confirmed":True})

    def test_new_identity_requires_explicit_confirmation(self):
        self.trusted()
        helper=self.service.helper
        helper.user.update(account_id=base64.b64encode(bytes(8)).decode(),activated=False)
        original=helper.request
        writes=[]
        def request(method,path,code=None,proof=None):
            if path=="/v1/prepare":
                if method=="GET":
                    return dict(helper.user,proof="b"*64,new_identity=True)
                writes.append(proof)
                helper.user.update(account_id=base64.b64encode(b"new-id01").decode(),activated=True)
                return {}
            return original(method,path,code)
        helper.request=request
        self.service.review({})
        self.assertTrue(self.service.snapshot()["preparation"]["new_identity"])
        self.assertEqual(writes,[])
        for confirmed in (None,False,"true"):
            with self.subTest(confirmed=confirmed):
                self.service.review({})
                with self.assertRaises(FlowError):
                    self.service.prepare({"confirmed":confirmed})
                self.assertEqual(writes,[])
        self.service.review({})
        self.service.prepare({"confirmed":True})
        self.assertEqual(writes,["b"*64])
        self.assertEqual(self.service.snapshot()["stage"],"pair")
        self.assertIsNone(self.service.preview)

    def test_disabled_remote_play_offers_setup_before_pairing(self):
        self.paired();helper=self.service.helper
        helper.calls.clear()
        account=helper.user["account_id"]
        helper.user["remote_play_enabled"]=False
        for action in ("pair","play"):
            with self.subTest(action=action):
                self.service._run(action,{})
                self.assertEqual(self.service.snapshot()["stage"],"setup")
                self.assertEqual(self.service.snapshot()["error"],"remote_play_disabled")
                self.assertEqual(helper.user["account_id"],account)
                self.assertNotIn(("POST","/v1/pair"),helper.calls)
        helper.user["remote_play_enabled"]=True
        self.service.refresh()
        self.assertEqual(self.service.snapshot()["stage"],"ready")

    def test_restore_with_id_and_disabled_remote_play_offers_setup(self):
        self.trusted();helper=self.service.helper;original=helper.request
        account=helper.user["account_id"]
        def request(method,path,**kwargs):
            if path=="/v1/restore":
                if method=="GET":return dict(helper.user,proof="b"*64,new_identity=False,recovering=True)
                helper.user["remote_play_enabled"]=False
                return {}
            return original(method,path,**kwargs)
        helper.request=request
        self.service.review({"kind":"restore"})
        self.service._run("restore",{"confirmed":True})
        state=self.service.snapshot()
        self.assertEqual(state["stage"],"setup")
        self.assertIsNone(state["error"])
        self.assertIn("Backup restored",state["message"])
        self.assertEqual(helper.user["account_id"],account)
        self.assertEqual(self.service.diagnostics()["events"][-1]["result"],"ok")

    def test_prepare_does_not_report_success_if_remote_play_stays_disabled(self):
        self.trusted();helper=self.service.helper;original=helper.request
        def request(method,path,**kwargs):
            if path=="/v1/prepare":
                if method=="GET":return dict(helper.user,proof="b"*64,new_identity=False)
                helper.user["remote_play_enabled"]=False
                return {}
            return original(method,path,**kwargs)
        helper.request=request
        self.service.review({})
        self.service._run("prepare",{"confirmed":True})
        self.assertEqual(self.service.snapshot()["stage"],"setup")
        self.assertEqual(self.service.snapshot()["error"],"remote_play_disabled")
        self.assertNotIn("setup saved",self.service.snapshot()["message"])

    def test_pending_transaction_routes_to_recovery_and_blocks_pairing(self):
        self.trusted();helper=self.service.helper
        helper.user["preparation_pending"]=True
        self.service._run("pair",{})
        self.assertEqual(self.service.snapshot()["stage"],"recovery")
        self.assertEqual(self.service.snapshot()["error"],"recovery_required")
        self.assertNotIn(("POST","/v1/pair"),helper.calls)
        helper.user["preparation_pending"]=False
        self.service.refresh()
        self.assertEqual(self.service.snapshot()["stage"],"pair")
        self.service.record("helper_preparation","diagnostic",-5,125830656,8)
        self.assertEqual(self.service.diagnostics()["events"][-1]["preparation_step"],8)

    def test_restore_without_account_id_reports_success_and_offers_setup(self):
        self.trusted();helper=self.service.helper;original=helper.request
        def request(method,path,**kwargs):
            if path=="/v1/restore":
                if method=="GET":return dict(helper.user,proof="b"*64,new_identity=False,recovering=True)
                helper.user.update(account_id=base64.b64encode(bytes(8)).decode(),activated=False)
                return {}
            return original(method,path,**kwargs)
        helper.request=request
        self.service.review({"kind":"restore"})
        self.service._run("restore",{"confirmed":True})
        state=self.service.snapshot()
        self.assertEqual(state["stage"],"activation")
        self.assertIsNone(state["error"])
        self.assertIn("Backup restored",state["message"])
        self.assertEqual(self.service.diagnostics()["events"][-1]["result"],"ok")

    def test_diagnostics_exclude_all_connection_data(self):
        self.paired();self.service.record("stream","quit",11)
        data=json.dumps(self.service.diagnostics())
        for secret in (self.service.helper.host,self.service.helper.token,self.service.status["account_id"],"Test user","test-only"):
            self.assertNotIn(secret,data)
        self.assertIn('"native_code": 11',data)

    def test_preparation_diagnostics_keep_numeric_context_only(self):
        self.trusted();self.service.protocol=3
        request=self.service.helper.request
        def diagnostic(method,path,**kwargs):
            if path=='/v1/diagnostics':
                return {'native_code':0,'preparation_native_code':-2146631165,
                        'preparation_key':125830656,'preparation_step':1,
                        'user':'private user','address':'private address'}
            if path=='/v1/prepare':
                raise FlowError('snapshot_failed','Settings read failed')
            return request(method,path,**kwargs)
        self.service.helper.request=diagnostic
        self.service._run('review',{})
        event=self.service.diagnostics()['events'][-1]
        self.assertEqual(event['registry_key'],125830656)
        self.assertEqual(event['preparation_step'],1)
        self.assertEqual(event['native_code'],-2146631165)
        self.assertNotIn('private',json.dumps(self.service.diagnostics()))
        self.service.record('helper_preparation','diagnostic',0,'private key',True)
        self.assertNotIn('registry_key',self.service.diagnostics()['events'][-1])
        self.assertNotIn('preparation_step',self.service.diagnostics()['events'][-1])

    def test_reconnect_waits_for_helper_network_recovery(self):
        self.paired();signature=self.service.saved['identity']
        with patch.object(self.service,'refresh',side_effect=[signature,FlowError('unreachable','offline'),signature]) as refresh, patch.object(self.service,'_stream',side_effect=[FlowError('disconnected','lost'),None]) as stream, patch.object(self.service.cancel,'wait'):
            self.service.play({})
        self.assertEqual(refresh.call_count,3)
        self.assertEqual(stream.call_count,2)
        self.assertEqual(self.service.state['stage'],'ready')

    def test_disconnect_with_unreachable_helper_still_reconnects(self):
        self.paired();helper=self.service.helper;original=helper.request;offline=[False]
        def request(method,path,**kwargs):
            if offline[0]:raise FlowError('unreachable','offline')
            return original(method,path,**kwargs)
        helper.request=request
        streams=[]
        def stream():
            streams.append(1)
            if len(streams)==1:
                helper.calls.clear();offline[0]=True
                raise FlowError('disconnected','lost')
        # The network returns during the reconnect backoff.
        with patch.object(self.service,'_stream',side_effect=stream), patch.object(self.service.cancel,'wait',side_effect=lambda *_:offline.__setitem__(0,False)):
            self.service.play({})
        self.assertEqual(len(streams),2)
        # The lease left behind by the failed release is ended before the new review.
        self.assertLess(helper.calls.index(('POST','/v1/session/end')),helper.calls.index(('GET','/v1/session')))
        self.assertIsNone(self.service.session_proof)
        self.assertEqual(self.service.state['stage'],'ready')

    def test_busy_pair_start_does_not_cancel_an_existing_request(self):
        self.trusted();helper=self.service.helper;original=helper.request
        def request(method,path,**kwargs):
            if (method,path)==('POST','/v1/pair'):
                raise FlowError('busy','An existing request is active')
            return original(method,path,**kwargs)
        helper.request=request;helper.calls.clear()
        with patch.object(self.service,'_register') as register,self.assertRaises(FlowError) as error:
            self.service.pair({})
        self.assertEqual(error.exception.code,'busy');register.assert_not_called()
        self.assertNotIn(('POST','/v1/cancel'),helper.calls)

    def test_terminal_pair_state_does_not_wait_until_timeout(self):
        self.trusted();helper=self.service.helper;original=helper.request
        def request(method,path,**kwargs):
            if (method,path)==('GET','/v1/pair'):return dict(helper.user,state='complete')
            return original(method,path,**kwargs)
        helper.request=request
        with patch.object(self.service,'_register') as register,self.assertRaises(FlowError) as error:
            self.service.pair({})
        self.assertEqual(error.exception.code,'expired');register.assert_not_called()
        self.assertIn(('POST','/v1/cancel'),helper.calls)

    def test_console_rejection_does_not_offer_a_blind_retry(self):
        process=Mock(returncode=1)
        process.communicate.return_value=('', 'ORBIT_PLAY_REGISTRATION_HTTP:403\nORBIT_PLAY_REGISTRATION_REASON:80108b03\nORBIT_PLAY_REGISTRATION_FAILED\n')
        process.poll.return_value=1
        with patch('orbit_play.service.subprocess.Popen',return_value=process),self.assertRaises(FlowError) as error:
            self.service._register({})
        self.assertEqual(error.exception.code,'pair_rejected')
        self.assertIn('PS5 rejected pairing',str(error.exception))
        self.assertNotIn('try again',str(error.exception))

    def test_cold_start_play_discovers_paired_console_and_streams(self):
        self.paired()
        self.service.close()
        cold=Service(self.store,FakeHelper)
        try:
            self.assertIsNone(cold.helper)
            self.assertTrue(cold.snapshot()['paired'])
            with patch.object(cold,'_stream') as stream:
                cold.play({})
            stream.assert_called_once()
            self.assertIsNotNone(cold.helper)
            self.assertIn(('POST','/v1/session/end'),cold.helper.calls)
            self.assertEqual(cold.state['stage'],'ready')
        finally:
            cold.close()

    def test_stale_saved_session_proof_is_released_before_new_stream(self):
        self.paired()
        helper=self.service.helper
        stale_proof='e'*64
        self.service.saved['active_session_proof']=stale_proof
        self.service.saved['active_session_host']=helper.host
        self.service._save()
        end_proofs=[]
        original=helper.request
        def request(method,path,**kwargs):
            if (method,path)==('POST','/v1/session/end'):
                end_proofs.append(kwargs.get('proof'))
            return original(method,path,**kwargs)
        helper.request=request
        with patch.object(self.service,'_stream'):
            self.service.play({})
        self.assertEqual(end_proofs,[stale_proof,'c'*64])
        self.assertNotIn('active_session_proof',self.service.saved)

    def test_busy_and_review_required_retry_in_open_session(self):
        self.paired()
        helper=self.service.helper
        original=helper.request
        get_attempts=[0]
        post_attempts=[0]
        def request(method,path,**kwargs):
            if (method,path)==('GET','/v1/session'):
                get_attempts[0]+=1
                if get_attempts[0]==1:
                    raise FlowError('busy','Busy')
            if (method,path)==('POST','/v1/session'):
                post_attempts[0]+=1
                if post_attempts[0]==1:
                    raise FlowError('busy','Busy')
                if post_attempts[0]==2:
                    raise FlowError('review_required','Review required')
            return original(method,path,**kwargs)
        helper.request=request
        with patch.object(self.service.cancel,'wait'),patch.object(self.service,'_stream'):
            self.service.play({})
        self.assertEqual(get_attempts[0],3)
        self.assertEqual(post_attempts[0],3)
