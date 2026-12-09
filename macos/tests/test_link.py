import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from orbit_play import link
from orbit_play.helper import FlowError, Helper
from orbit_play.service import Service
from orbit_play.storage import Store
from test_service import FakeHelper

PS5_KEY = base64.b64encode(b'p' * 32).decode()
COMPUTER_KEY = base64.b64encode(b'c' * 32).decode()


class LinkHelper(FakeHelper):
    """A helper with Orbit Link. At home it answers on its address; away only through Orbit Link."""
    home = [True]
    console = {'configured': False}
    calls_link = []

    def request(self, method, path, code=None, proof=None, extra=None, limit=8192):
        if self.via is None and not self.home[0]:
            error = FlowError('unreachable', 'offline')
            error.refused = getattr(self, 'refuse', False)
            raise error
        if path == '/v1/health':
            return dict(super().request(method, path), link=True)
        return super().request(method, path, code, proof, extra, limit)

    def link(self, method, action='', **fields):
        self.request('GET', '/v1/health')
        self.calls_link.append((method, action, fields))
        if not self.token:
            raise FlowError('locked', 'Trust this computer')
        if method == 'GET':
            return dict(self.console)
        if action == 'setup':
            self.console.update(configured=True, device={'key': PS5_KEY, 'server': fields.get('server') or 'https://link.example.test'},
                                candidates=['198.51.100.7:41701', '10.23.0.2:41701'])
            return {'ok': True}
        if action == 'invite':
            return {'ok': True, 'code': 'ABCD-EFGH', 'expires_in': 600}
        if action == 'leave':
            self.console.clear(); self.console['configured'] = False
            return {'ok': True}
        if action == 'key':
            return {'key': 'b' * 64}
        raise AssertionError(action)


class FakeNode:
    def __init__(self):
        self.is_running = False
        self.started = 0.0
        self.configured = False
        self.ps5 = {'key': PS5_KEY, 'kind': 'ps5', 'online': True, 'path': 'direct', 'rtt_ms': 31}
        self.forwards = []
        self.server_state = 'connected'
        self.calls = []
        self.port_error = None

    def running(self):
        return self.is_running

    def start(self):
        if not self.is_running:
            self.is_running = True
            self.started = time.monotonic() - 60

    def stop(self):
        self.is_running = False

    def status(self):
        status = {'configured': self.configured}
        if self.configured:
            status.update(server={'state': self.server_state}, peers=[dict(self.ps5)],
                          forwards=[dict(f) for f in self.forwards])
        return status

    def act(self, action, fields):
        self.calls.append((action, fields))
        if action == 'setup':
            self.configured = True
            return {'ok': True}
        if action == 'add-forward':
            assert fields == {'peer': PS5_KEY, 'preset': 'remote-play'}
            self.forwards = [{'peer': PS5_KEY, 'protocol': p, 'port': n, 'error': self.port_error if n == 9295 else None}
                             for p, n in link.REMOTE_PLAY]
            return {'ok': True}
        if action == 'leave':
            self.configured = False; self.forwards = []
            return {'ok': True}
        raise AssertionError(action)


class AwayFromHomeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        LinkHelper.home = [True]
        LinkHelper.console = {'configured': False}
        LinkHelper.calls_link = []
        LinkHelper.via = None
        self.node = FakeNode()
        self.service = Service(self.store, LinkHelper, link_node=self.node)
        self.service.cancel.wait = lambda *_: None

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def at_home_and_trusted(self):
        with self.assertRaises(FlowError):
            self.service.find({'host': '10.23.0.2'})
        self.service.trust({'code': '123456'})
        self.assertEqual(self.service.route, 'home')
        self.assertTrue(self.service.link_available)

    def set_up_link(self, **values):
        self.at_home_and_trusted()
        self.service.link_setup(values)

    def test_setup_puts_the_ps5_and_this_computer_in_one_network(self):
        self.set_up_link()
        self.assertEqual(LinkHelper.calls_link[:2], [('GET', '', {}), ('POST', 'setup', {'server': '', 'network': 'Home', 'code': ''})])
        self.assertIn(('POST', 'invite', {}), LinkHelper.calls_link)
        self.assertEqual(self.node.calls[0], ('setup', {'server': 'https://link.example.test', 'code': 'ABCD-EFGH'}))
        self.assertEqual(self.node.calls[1][0], 'add-forward')
        self.assertEqual(self.store.load()['link'], {'host': '10.23.0.2', 'key': PS5_KEY, 'token': 'b' * 64})
        snapshot = self.service.snapshot()['link']
        self.assertEqual((snapshot['available'], snapshot['configured'], snapshot['route']), (True, True, 'home'))
        self.assertIn('Play away from home is on', self.service.state['message'])

    def test_setup_uses_your_own_server_and_refuses_odd_addresses(self):
        self.set_up_link(server='https://link.example.org')
        self.assertEqual(LinkHelper.calls_link[1], ('POST', 'setup', {'server': 'https://link.example.org', 'network': 'Home', 'code': ''}))
        self.assertEqual(self.node.calls[0][1]['server'], 'https://link.example.org')
        for server in ('ftp://x', 'https://a b', 'https://x"y', 'x' * 200):
            with self.assertRaises(FlowError) as error:
                self.service.link_setup({'server': server})
            self.assertEqual(error.exception.code, 'link_field')

    def test_setup_passes_a_code_from_your_own_server(self):
        self.set_up_link(server='https://link.example.org', code=' abcd-efgh ')
        self.assertEqual(LinkHelper.calls_link[1], ('POST', 'setup', {'server': 'https://link.example.org', 'network': 'Home', 'code': 'abcd-efgh'}))
        for code in ('a b', 'x' * 40, 7):
            with self.assertRaises(FlowError) as error:
                self.service.link_setup({'code': code})
            self.assertEqual(error.exception.code, 'link_field')

    def test_setup_reuses_a_configured_ps5_and_moves_this_computer_to_its_network(self):
        LinkHelper.console = {'configured': True, 'device': {'key': PS5_KEY, 'server': 'https://link.example.test'}}
        self.node.configured = True
        self.node.ps5 = dict(self.node.ps5, key=COMPUTER_KEY)  # a network without this PS5
        self.at_home_and_trusted()
        original = self.node.act
        def act(action, fields):
            if action == 'setup':
                self.node.ps5['key'] = PS5_KEY
            return original(action, fields)
        self.node.act = act
        self.service.link_setup({})
        self.assertNotIn(('POST', 'setup'), [c[:2] for c in LinkHelper.calls_link])
        self.assertEqual([c[0] for c in self.node.calls], ['leave', 'setup', 'add-forward'])

    def test_setup_only_at_home(self):
        with self.assertRaises(FlowError) as error:
            self.service.link_setup({})
        self.assertEqual(error.exception.code, 'state')
        self.set_up_link()
        self.service.route = 'away'
        with self.assertRaises(FlowError) as error:
            self.service.link_setup({})
        self.assertEqual(error.exception.code, 'link_home')

    def test_away_from_home_the_helper_is_reached_through_orbit_link(self):
        self.set_up_link()
        self.service.change({})
        self.node.stop()
        LinkHelper.home = [False]
        self.service.find({'host': '10.23.0.2'})
        self.assertEqual(self.service.route, 'away')
        self.assertEqual(self.service.helper.via, ('127.0.0.1', 34179))
        self.assertEqual(self.service.helper.host, '10.23.0.2')
        # The away key opens the helper; this computer's key for home stays saved for home.
        self.assertEqual(self.service.helper.token, 'b' * 64)
        self.assertEqual(self.store.load()['token'], 'd' * 64)
        self.assertTrue(self.node.running())
        self.assertEqual(self.service.snapshot()['link']['route'], 'away')

    def test_trusting_again_at_home_also_renews_the_key_for_away(self):
        self.set_up_link()
        # As after Forget computers on the PS5: neither saved key works any more.
        self.service.saved['link']['token'] = 'c' * 64
        self.service.saved['token'] = ''
        self.service.change({})
        self.at_home_and_trusted()
        saved = self.store.load()
        self.assertEqual((saved['token'], saved['link']['token']), ('d' * 64, 'b' * 64))

    def test_play_away_from_home_belongs_to_one_saved_ps5_at_a_time(self):
        self.set_up_link()
        self.assertFalse(self.service.snapshot()['link']['elsewhere'])
        with self.assertRaises(FlowError):
            self.service.find({'host': '10.23.0.3'})
        self.service.trust({'code': '123456'})
        snapshot = self.service.snapshot()
        self.assertEqual((snapshot['link']['configured'], snapshot['link']['elsewhere']), (False, True))
        self.assertEqual([(row['host'], row['away']) for row in snapshot['consoles']], [('10.23.0.3', False), ('10.23.0.2', True)])
        # Trusting the second PS5 asked nothing of the first one's Orbit Link setup.
        self.assertEqual(self.store.load()['link'], {'host': '10.23.0.2', 'key': PS5_KEY, 'token': 'b' * 64})
        # Removing the PS5 it was set up for leaves Orbit Link too.
        self.service.remove({'host': '10.23.0.2'})
        self.assertEqual(self.node.calls[-1][0], 'leave')
        self.assertNotIn('link', self.store.load())
        self.assertFalse(self.service.snapshot()['link']['elsewhere'])

    def test_away_from_home_the_stream_uses_the_forwarded_ports(self):
        self.set_up_link()
        LinkHelper.home = [False]
        self.service.find({'host': '10.23.0.2'})
        self.service.saved['registration'] = {'host': '10.23.0.2', 'target': 'PS5_1', 'regist_key': 'test-only',
                                              'nickname': 'Test', 'morning': '00' * 16}
        process = Mock(returncode=0)
        process.stdout.__iter__ = lambda _: iter(())
        process.stdin.closed = False
        with patch('orbit_play.service.subprocess.Popen', return_value=process), self.assertRaises(FlowError):
            self.service._stream()
        self.assertEqual(json.loads(process.stdin.write.call_args_list[0].args[0])['registration']['host'], '127.0.0.1')
        self.assertEqual(self.service.saved['registration']['host'], '10.23.0.2')

    def test_away_with_the_ps5_offline_says_so(self):
        self.set_up_link()
        LinkHelper.home = [False]
        self.node.ps5.update(online=False, path='none')
        with self.assertRaises(FlowError) as error:
            self.service.find({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'away_offline')
        self.assertIsNone(self.service.route)

    def test_at_home_without_the_helper_suggests_starting_it(self):
        self.set_up_link()
        LinkHelper.home = [False]
        LinkHelper.refuse = True
        self.node.ps5.update(online=False, path='none')
        try:
            with self.assertRaises(FlowError) as error:
                self.service.find({'host': '10.23.0.2'})
        finally:
            del LinkHelper.refuse
        self.assertEqual(error.exception.code, 'unreachable')
        self.assertIn('Start helper on PS5', str(error.exception))

    def test_blocked_direct_connection_is_explained(self):
        self.set_up_link()
        LinkHelper.home = [False]
        self.node.ps5.update(online=True, path='none')
        clock = [0.0]
        with patch('orbit_play.service.time.monotonic', side_effect=lambda: clock.__setitem__(0, clock[0] + 5) or clock[0]):
            self.node.started = -100
            with self.assertRaises(FlowError) as error:
                self.service.find({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'away_blocked')
        # While Orbit Link sees the PS5, guessing a way through a strict network gets a minute,
        # and the app says it is still connecting.
        self.assertGreaterEqual(clock[0], 60)
        self.assertIn('up to a minute', self.service.state['message'])

    def test_a_direct_path_found_after_half_a_minute_is_used(self):
        self.set_up_link()
        LinkHelper.home = [False]
        self.node.ps5.update(online=True, path='none')
        clock = [0.0]

        def tick():
            clock[0] += 5
            if clock[0] >= 45:
                self.node.ps5.update(path='direct')  # the guessing found a way through
            return clock[0]
        with patch('orbit_play.service.time.monotonic', side_effect=tick):
            self.node.started = -100
            self.service.find({'host': '10.23.0.2'})
        self.assertEqual(self.service.route, 'away')

    def test_a_busy_remote_play_port_is_reported(self):
        self.at_home_and_trusted()
        self.node.port_error = 'address in use'
        with self.assertRaises(FlowError) as error:
            self.service.link_setup({})
        self.assertEqual(error.exception.code, 'link_ports')
        self.assertIn('9295', str(error.exception))
        self.assertNotIn('link', self.store.load())

    def test_turning_off_at_home_removes_the_ps5_and_this_computer(self):
        self.set_up_link()
        self.service.link_off({})
        self.assertIn(('POST', 'leave', {}), LinkHelper.calls_link)
        self.assertEqual(self.node.calls[-1][0], 'leave')
        self.assertFalse(self.node.running())
        self.assertNotIn('link', self.store.load())
        self.assertFalse(self.service.snapshot()['link']['configured'])

    def test_forget_also_leaves_orbit_link(self):
        self.set_up_link()
        self.service.forget({})
        self.assertEqual(self.node.calls[-1][0], 'leave')
        self.assertNotIn('link', self.store.load())

    def test_without_link_setup_an_unreachable_console_never_starts_the_node(self):
        LinkHelper.home = [False]
        with self.assertRaises(FlowError) as error:
            self.service.find({'host': '10.23.0.2'})
        self.assertEqual(error.exception.code, 'unreachable')
        self.assertFalse(self.node.running())


class SetUpFromAnywhereTests(unittest.TestCase):
    """A computer that was never on the PS5's network: away code and trust code from the PS5's page."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = Store(self.temp.name)
        LinkHelper.home = [False]  # this computer can't reach the console's network
        LinkHelper.console = {'configured': True, 'device': {'key': PS5_KEY, 'server': 'https://link.orbitplay.dev'},
                              'candidates': ['198.51.100.7:41701', '10.23.0.2:41701']}
        LinkHelper.calls_link = []
        LinkHelper.via = None
        self.node = FakeNode()
        self.service = Service(self.store, LinkHelper, link_node=self.node)
        self.service.cancel.wait = lambda *_: None

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def test_join_trust_and_remember_the_console_by_its_home_address(self):
        self.service.link_join({'code': ' abcd-efgh ', 'trust': '123456'})
        self.assertEqual(self.node.calls[0], ('setup', {'server': 'https://link.orbitplay.dev', 'code': 'abcd-efgh'}))
        self.assertEqual(self.service.route, 'away')
        self.assertEqual(self.service.helper.host, '10.23.0.2')
        self.assertEqual(self.service.helper.via, ('127.0.0.1', 34179))
        self.assertEqual(self.store.load()['link'], {'host': '10.23.0.2', 'key': PS5_KEY, 'token': 'b' * 64})
        # The trust code also gave a key for home, so back home no code is asked for.
        self.assertEqual(self.store.load()['token'], 'd' * 64)
        self.assertEqual(self.service.state['stage'], 'pair')
        self.assertEqual(self.service.state['host'], '10.23.0.2')
        # Later runs find it away from home like any other console.
        self.service.change({})
        self.service.find({'host': '10.23.0.2'})
        self.assertEqual(self.service.route, 'away')

    def test_your_own_server_and_wrong_codes(self):
        self.service.link_join({'code': 'ABCD-EFGH', 'trust': '123456', 'server': 'https://link.example.org'})
        setup = next(call for call in self.node.calls if call[0] == 'setup')
        self.assertEqual(setup[1]['server'], 'https://link.example.org')
        for values, code in (({'code': 'a b', 'trust': '123456'}, 'link_field'), ({'code': 'ABCD-EFGH', 'trust': '12345'}, 'code'),
                             ({'code': 'ABCD-EFGH', 'trust': '123456', 'server': 'ftp://x'}, 'link_field')):
            with self.assertRaises(FlowError) as error:
                self.service.link_join(values)
            self.assertEqual(error.exception.code, code)

    def test_a_used_code_is_explained(self):
        self.node.act = lambda action, fields: None if action == 'setup' else {'ok': True}
        with self.assertRaises(FlowError) as error:
            self.service.link_join({'code': 'ABCD-EFGH', 'trust': '123456'})
        self.assertEqual(error.exception.code, 'link_join')
        self.assertIn('works once', str(error.exception))

    def test_pairing_through_orbit_link_registers_with_the_forwards(self):
        self.service.link_join({'code': 'ABCD-EFGH', 'trust': '123456'})
        sent = {}
        def register(payload):
            sent.update(payload)
            return json.dumps({'host': '127.0.0.1', 'target': 'PS5_1', 'regist_key': 'test-only', 'nickname': 'PS5', 'morning': '00' * 16})
        with patch.object(self.service, '_register', side_effect=register), patch.object(self.service, '_session_review', return_value='c' * 64):
            self.service.pair({})
        self.assertEqual(sent['host'], '127.0.0.1')
        self.assertEqual(self.store.load()['registration']['host'], '10.23.0.2', 'saved under its home address')


class Reply(BaseHTTPRequestHandler):
    answers = {}
    seen = []

    def log_message(self, *_):
        pass

    def answer(self):
        type(self).seen.append((self.command, self.path, dict(self.headers)))
        status, body = type(self).answers.get(self.path, (404, {'code': 'route'}))
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = answer


class HelperLinkTests(unittest.TestCase):
    def setUp(self):
        Reply.answers, Reply.seen = {}, []
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Reply)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.helper = Helper('10.23.0.2', 'a' * 64)
        self.helper.via = ('127.0.0.1', self.server.server_port)

    def tearDown(self):
        self.server.shutdown(); self.server.server_close()

    def test_setup_fields_travel_in_headers(self):
        Reply.answers['/v1/link/setup'] = (200, {'ok': True, 'message': 'Joined.'})
        self.helper.link('POST', 'setup', server='https://link.example.org', network='Home')
        method, path, headers = Reply.seen[0]
        self.assertEqual((method, path), ('POST', '/v1/link/setup'))
        self.assertEqual(headers['X-Orbit-Play-Link-Server'], 'https://link.example.org')
        self.assertEqual(headers['X-Orbit-Play-Link-Network'], 'Home')
        self.assertNotIn('X-Orbit-Play-Link-Code', headers)
        self.assertEqual(headers['Authorization'], 'Bearer ' + 'a' * 64)

    def test_unsafe_fields_never_leave_this_computer(self):
        for server in ('https://x\r\nX-Evil: 1', 'x' * 160, 'https://ü.example'):
            with self.assertRaises(FlowError):
                self.helper.link('POST', 'setup', server=server)
        self.assertEqual(Reply.seen, [])

    def test_link_errors_show_fixed_text_only(self):
        Reply.answers['/v1/link/setup'] = (409, {'ok': False, 'error': '<b>server says</b>'})
        with self.assertRaises(FlowError) as error:
            self.helper.link('POST', 'setup')
        self.assertEqual(error.exception.code, 'link_refused')
        self.assertNotIn('server says', str(error.exception))
        Reply.answers['/v1/link'] = (503, {'code': 'link_unavailable'})
        with self.assertRaises(FlowError) as error:
            self.helper.link('GET')
        self.assertEqual(error.exception.code, 'link_unavailable')

    def test_status_may_be_larger_than_other_answers(self):
        Reply.answers['/v1/link'] = (200, {'configured': True, 'peers': [{'name': 'x' * 100}] * 100})
        self.assertEqual(len(self.helper.link('GET')['peers']), 100)

    def test_a_helper_that_is_streaming_says_so_by_name(self):
        # The app must tell "someone is streaming" from an older helper without the route.
        Reply.answers['/v1/quit'] = (409, {'code': 'streaming'})
        with self.assertRaises(FlowError) as error:
            self.helper.request('POST', '/v1/quit')
        self.assertEqual(error.exception.code, 'streaming')

    def test_away_failures_name_orbit_link(self):
        self.server.shutdown(); self.server.server_close()
        with self.assertRaises(FlowError) as error:
            self.helper.request('GET', '/v1/health')
        self.assertIn('through Orbit Link', str(error.exception))


@unittest.skipUnless(link.node_path().is_file(), 'needs the Orbit Link node (cargo build --release -p link-node in link/)')
class NodeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.node = link.Node(self.temp.name + '/link')

    def tearDown(self):
        self.node.stop()
        self.temp.cleanup()

    def test_starts_answers_and_stops(self):
        with patch.dict('os.environ', {'ORBIT_LINK_NO_PORTMAP': '1'}):
            self.node.start()
        status = self.node.status()
        self.assertEqual((status['kind'], status['configured']), ('computer', False))
        self.assertIsNone(self.node.act('invite', {}))
        process = self.node.process
        self.node.stop()
        self.assertIsNotNone(process.poll())
        with self.assertRaises(FlowError):
            self.node.status()

    def test_ends_with_orbit_play(self):
        with patch.dict('os.environ', {'ORBIT_LINK_NO_PORTMAP': '1'}):
            self.node.start()
        process = self.node.process
        # Orbit Play went away without stopping it: its end of the pipe closes.
        process.stdin.close()
        process.wait(timeout=5)
        self.node.process = None

    def test_refuses_other_host_names(self):
        with patch.dict('os.environ', {'ORBIT_LINK_NO_PORTMAP': '1'}):
            self.node.start()
        import http.client
        connection = http.client.HTTPConnection('127.0.0.1', self.node.port, timeout=5)
        connection.request('GET', '/api/status', headers={'Host': f'rebind.example:{self.node.port}'})
        self.assertEqual(connection.getresponse().status, 403)
        connection.close()


class ForwardTests(unittest.TestCase):
    def test_forwards_must_cover_every_remote_play_port(self):
        rows = [{'peer': PS5_KEY, 'protocol': p, 'port': n, 'error': None} for p, n in link.REMOTE_PLAY]
        self.assertEqual(link.forwarded({'forwards': rows}, PS5_KEY), (True, []))
        self.assertEqual(link.forwarded({'forwards': rows[1:]}, PS5_KEY), (False, []))
        rows[0]['error'] = 'in use'
        self.assertEqual(link.forwarded({'forwards': rows}, PS5_KEY), (True, [9295]))
        self.assertEqual(link.forwarded({'forwards': rows}, COMPUTER_KEY), (False, []))


if __name__ == '__main__':
    unittest.main()
