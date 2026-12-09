"""Start the helper through local stand-ins for Payload Manager and an ELF loader."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from orbit_play import loader
from orbit_play.helper import FlowError

ELF = b'\x7fELF\x02\x01' + bytes(12) + (62).to_bytes(2, 'little') + bytes(200)


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class FakeManager(ThreadingHTTPServer):
    """Payload Manager 0.6's upload, list and launch routes: actions are POSTs
    carrying its request marker, as 0.6.0 requires; earlier versions accept them too.

    Its Autoload setting too: 'autoload' is its list file, a line each. With slots=False it is a
    version from before 0.6.0, which lists no slots and reads a config update as plain text."""

    def __init__(self, upload='OK', launch='OK', listing=None, autoload=(), enabled=True, slots=True,
                 keeps=True, config=True):
        self.calls, self.uploads, self.configs = [], [], []
        self.upload, self.launch = upload, launch
        self.listing = listing
        self.autoload, self.enabled = list(autoload), enabled
        self.slots, self.keeps, self.config = slots, keeps, config
        manager = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, text, content='text/plain'):
                data = text.encode()
                self.send_response(200)
                self.send_header('Content-Type', content)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def action(self):
                return self.path.startswith(('/manage:upload', '/loadpayload:', '/process_kill', '/set_config'))

            def do_GET(self):
                manager.calls.append(('GET', self.path))
                if self.action():
                    self.send_error(405)
                elif self.path == '/list_payloads':
                    paths = manager.listing if manager.listing is not None else (
                        ['/data/pldmgr/payloads/local/kstuff/kstuff.elf'] +
                        (['/data/pldmgr/payloads/local/orbit-play/orbit-play.elf'] if manager.uploads else []))
                    items = [{'slot': '/'.join(path.split('/')[-3:-1]), 'path': path} for path in paths] if isinstance(paths, list) else []
                    listed = {'self': {'id': 'pldmgr'}, 'items': items, 'payloads': paths} if manager.slots else {'payloads': paths}
                    self.reply(json.dumps(listed), 'application/json')
                elif self.path == '/get_config' and manager.config:
                    self.reply(json.dumps({'AUTOLOAD_ENABLED': manager.enabled, 'AUTOLOAD_LIST': ','.join(manager.autoload),
                                           'LAST_REPOSITORY_UPDATE': 0, 'AUTOLOAD_DELAY': 0}), 'application/json')
                else:
                    self.send_error(404)

            def set_config(self, text):
                """The list is saved whole from one comma-separated string; AUTOLOAD_ENABLED only when sent."""
                if manager.slots:
                    # Since 0.6.0: real JSON, checked whole before anything is saved.
                    try:
                        update = json.loads(text)
                        entries = update.get('AUTOLOAD_LIST')
                        if (type(update.get('AUTOLOAD_ENABLED', True)) is not bool or not isinstance(entries, (str, type(None)))
                                or any(ord(c) < 32 or ord(c) == 127 for c in entries or '')):
                            raise ValueError()
                    except (ValueError, AttributeError):
                        self.send_error(400)
                        return
                    enabled = update.get('AUTOLOAD_ENABLED')
                    entries = None if entries is None else [entry.strip() for entry in entries.split(',') if entry.strip()]
                else:
                    # Before 0.6.0: the text after each key, the list up to the next quote. Always OK.
                    enabled = entries = None
                    if '"AUTOLOAD_ENABLED"' in text:
                        value = text.split('"AUTOLOAD_ENABLED"', 1)[1].split(':', 1)[1].lstrip(' ')
                        enabled = True if value.startswith('true') else False if value.startswith('false') else None
                    if '"AUTOLOAD_LIST"' in text:
                        value = text.split('"AUTOLOAD_LIST"', 1)[1].split(':', 1)[1].lstrip(' "')
                        entries = [entry for entry in value[:max(value.find('"'), 0)].split(',') if entry]
                if manager.keeps:
                    if entries is not None:
                        manager.autoload = entries
                    if enabled is not None:
                        manager.enabled = enabled
                self.reply('OK')

            def do_POST(self):
                manager.calls.append(('POST', self.path))
                body = self.rfile.read(int(self.headers.get('Content-Length') or 0))
                if not self.action():
                    self.send_error(405)
                elif self.headers.get('X-PLDMGR-Request') != '1':
                    self.send_error(403)
                elif self.path.startswith('/loadpayload:'):
                    self.reply(manager.launch)
                elif self.path.startswith('/process_kill'):
                    killed = self.path == '/process_kill?pid=93'
                    self.reply(json.dumps({'ok': killed, 'message': 'Killed' if killed else 'Failed to kill'}), 'application/json')
                elif self.path == '/set_config':
                    manager.configs.append((self.headers.get('Content-Type'), body.decode()))
                    self.set_config(body.decode())
                elif manager.uploads and 'mode=replace' not in self.path:
                    self.send_error(500)  # 0.6 refuses a stored name unless told to replace it
                else:
                    manager.uploads.append(body)
                    self.reply(manager.upload)

        super().__init__(('127.0.0.1', 0), Handler)
        self.port = self.server_address[1]
        # A short poll, so each test's shutdown() returns at once.
        threading.Thread(target=self.serve_forever, kwargs={'poll_interval': .02}, daemon=True).start()


class FakeLoader:
    """A raw ELF loader: reads until the sender closes, then closes too."""

    def __init__(self, keep_open=False):
        self.received = bytearray()
        self.keep_open = keep_open
        self.release = threading.Event()
        self.server = socket.create_server(('127.0.0.1', 0))
        self.port = self.server.getsockname()[1]
        self.done = threading.Event()
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        try:
            connection, _ = self.server.accept()
        except OSError:
            return  # Closed by a test that never sent anything.
        with connection:
            while data := connection.recv(65536):
                self.received += data
            self.done.set()
            if self.keep_open:
                self.release.wait(5)

    def close(self):
        self.release.set()
        self.server.close()


class LoaderTests(unittest.TestCase):
    def test_payload_manager_uploads_and_launches_the_listed_helper_once(self):
        manager = FakeManager()
        self.addCleanup(manager.shutdown)
        self.assertEqual(loader.start_helper('127.0.0.1', ELF, manager.port, free_port()), 'payload-manager')
        self.assertEqual(manager.uploads, [ELF])
        self.assertIn(('POST', '/manage:upload?filename=orbit-play.elf&mode=replace'), manager.calls)
        launches = [(method, path) for method, path in manager.calls if path.startswith('/loadpayload:')]
        self.assertEqual(launches, [('POST', '/loadpayload:/data/pldmgr/payloads/local/orbit-play/orbit-play.elf')])

    def test_the_uploaded_helper_is_started_even_beside_one_from_a_payload_source(self):
        manager = FakeManager(listing=['/data/pldmgr/payloads/repo/orbit-play/orbit-play.elf',
                                       '/data/pldmgr/payloads/local/orbit-play/orbit-play.elf'])
        self.addCleanup(manager.shutdown)
        self.assertEqual(loader.start_helper('127.0.0.1', ELF, manager.port, free_port()), 'payload-manager')
        launches = [path for method, path in manager.calls if path.startswith('/loadpayload:')]
        self.assertEqual(launches, ['/loadpayload:/data/pldmgr/payloads/local/orbit-play/orbit-play.elf'])

    def test_a_stored_helper_is_replaced_when_sent_again(self):
        manager = FakeManager()
        self.addCleanup(manager.shutdown)
        for _ in range(2):
            self.assertEqual(loader.start_helper('127.0.0.1', ELF, manager.port, free_port()), 'payload-manager')
        self.assertEqual(manager.uploads, [ELF, ELF])

    def test_payload_manager_stops_a_running_helper_by_its_process(self):
        manager = FakeManager()
        self.addCleanup(manager.shutdown)
        loader.PayloadManager('127.0.0.1', manager.port).stop(93)
        self.assertIn(('POST', '/process_kill?pid=93'), manager.calls)
        with self.assertRaises(FlowError) as error:
            loader.PayloadManager('127.0.0.1', manager.port).stop(94)
        self.assertEqual(error.exception.code, 'replace_manual')
        self.assertIn('Stop orbit-play.elf in Payload Manager', str(error.exception))

    # Auto-start: Orbit Play's helper on Payload Manager's Autoload list.

    def manager(self, **settings):
        manager = FakeManager(**settings)
        self.addCleanup(manager.shutdown)
        return manager, loader.PayloadManager('127.0.0.1', manager.port)

    def test_auto_start_adds_the_stored_helper_and_keeps_the_rest_of_the_list(self):
        manager, payloads = self.manager(autoload=['kstuff.elf', '!3000', 'repo/ftpsrv'])
        self.assertEqual(payloads.autostart(), 'off')
        self.assertEqual(payloads.set_autostart(True, ELF), 'on')
        # The helper is stored first, then named by the slot it was stored in.
        self.assertEqual(manager.uploads, [ELF])
        self.assertEqual(manager.autoload, ['kstuff.elf', '!3000', 'repo/ftpsrv', 'local/orbit-play'])
        self.assertEqual(manager.configs, [('application/json', '{"AUTOLOAD_LIST":"kstuff.elf,!3000,repo/ftpsrv,local/orbit-play"}')])
        self.assertTrue(manager.enabled)
        self.assertEqual(payloads.autostart(), 'on')

    def test_autoload_that_is_off_is_turned_on_only_when_the_helper_is_all_it_starts(self):
        for autoload, answer, sent in (([], 'on', '{"AUTOLOAD_ENABLED":true,"AUTOLOAD_LIST":"local/orbit-play"}'),
                                       (['!2000'], 'on', '{"AUTOLOAD_ENABLED":true,"AUTOLOAD_LIST":"!2000,local/orbit-play"}'),
                                       (['local/orbit-play'], 'on', '{"AUTOLOAD_ENABLED":true,"AUTOLOAD_LIST":"local/orbit-play"}'),
                                       (['kstuff.elf'], 'listed', '{"AUTOLOAD_LIST":"kstuff.elf,local/orbit-play"}'),
                                       (['kstuff.elf', 'local/orbit-play'], 'listed', None)):
            with self.subTest(autoload=autoload):
                manager, payloads = self.manager(autoload=autoload, enabled=False)
                self.assertEqual(payloads.set_autostart(True, ELF), answer)
                self.assertEqual(manager.enabled, answer == 'on')
                self.assertEqual([body for _, body in manager.configs], [sent] if sent else [])
                self.assertEqual(payloads.autostart(), answer)

    def test_auto_start_off_takes_only_the_helper_off_the_list(self):
        stored = ['/data/pldmgr/payloads/local/kstuff/kstuff.elf', '/data/pldmgr/payloads/repo/orbit-play/orbit-play.elf',
                  '/data/pldmgr/payloads/local/orbit-play/orbit-play.elf']
        manager, payloads = self.manager(listing=stored, autoload=['kstuff.elf', 'orbit-play.elf', '!500', 'local/orbit-play',
                                                                   'repo/orbit-play', '/mnt/usb0/orbit-play.elf'])
        self.assertEqual(payloads.autostart(), 'on')
        self.assertEqual(payloads.set_autostart(False), 'off')
        self.assertEqual(manager.autoload, ['kstuff.elf', '!500'])
        # Autoload itself stays as it was, for the other payloads; nothing is uploaded or removed.
        self.assertTrue(manager.enabled)
        self.assertEqual(manager.uploads, [])
        manager, payloads = self.manager(autoload=['local/orbit-play'])
        self.assertEqual(payloads.set_autostart(False), 'off')
        self.assertEqual((manager.autoload, manager.configs[0][1]), ([], '{"AUTOLOAD_LIST":""}'))

    def test_auto_start_that_is_already_as_asked_leaves_the_list_alone(self):
        manager, payloads = self.manager(autoload=['kstuff.elf', 'local/orbit-play'])
        self.assertEqual(payloads.set_autostart(True, ELF), 'on')
        # Only the stored helper is renewed, so Autoload starts this app's version.
        self.assertEqual((manager.configs, manager.uploads), ([], [ELF]))
        manager, payloads = self.manager(autoload=['kstuff.elf'])
        self.assertEqual(payloads.set_autostart(False), 'off')
        self.assertEqual((manager.configs, manager.uploads), ([], []))
        # A copy added from a payload source is the user's own: it counts, and is left as it is.
        manager, payloads = self.manager(listing=['/data/pldmgr/payloads/repo/orbit-play/orbit-play.elf'], autoload=['repo/orbit-play'])
        self.assertEqual(payloads.set_autostart(True, ELF), 'on')
        self.assertEqual((manager.configs, manager.uploads), ([], []))

    def test_auto_start_on_payload_manager_before_slots_uses_the_file_name(self):
        manager, payloads = self.manager(slots=False, autoload=['kstuff.elf'])
        self.assertEqual(payloads.set_autostart(True, ELF), 'on')
        self.assertEqual(manager.autoload, ['kstuff.elf', 'orbit-play.elf'])
        self.assertEqual(payloads.set_autostart(False), 'off')
        self.assertEqual(manager.autoload, ['kstuff.elf'])
        manager, payloads = self.manager(slots=False, autoload=[], enabled=False)
        self.assertEqual(payloads.set_autostart(True, ELF), 'on')
        self.assertEqual((manager.autoload, manager.enabled), (['orbit-play.elf'], True))
        self.assertEqual(payloads.set_autostart(False), 'off')
        self.assertEqual((manager.autoload, manager.enabled), ([], True))

    def test_a_list_that_cannot_be_sent_back_whole_is_left_alone(self):
        for entry in ('my "own".elf', 'back\\slash.elf', 'caf\u00e9.elf', 'x' * 300, 'y' * 3600):
            for on in (True, False):
                with self.subTest(entry=entry[:20], on=on):
                    autoload = [entry, 'kstuff.elf'] + ([] if on else ['local/orbit-play'])
                    manager, payloads = self.manager(autoload=autoload)
                    with self.assertRaises(FlowError) as error:
                        payloads.set_autostart(on, ELF if on else None)
                    self.assertEqual(error.exception.code, 'autostart_manual')
                    self.assertIn('in Payload Manager on the PS5', str(error.exception))
                    self.assertEqual((manager.autoload, manager.configs, manager.uploads), (autoload, [], []))

    def test_a_change_payload_manager_did_not_keep_is_reported(self):
        manager, payloads = self.manager(keeps=False)
        with self.assertRaises(FlowError) as error:
            payloads.set_autostart(True, ELF)
        self.assertEqual(error.exception.code, 'autostart_failed')
        manager, payloads = self.manager(upload='ERROR')
        with self.assertRaises(FlowError) as error:
            payloads.set_autostart(True, ELF)
        self.assertEqual(error.exception.code, 'autostart_failed')
        self.assertEqual((manager.autoload, manager.configs), ([], []))

    def test_auto_start_needs_a_payload_manager_with_autoload(self):
        nothing = loader.PayloadManager('127.0.0.1', free_port())
        for call in (nothing.autostart, lambda: nothing.set_autostart(True, ELF), lambda: nothing.set_autostart(False)):
            with self.assertRaises(FlowError) as error:
                call()
            self.assertEqual(error.exception.code, 'autostart_unavailable')
            self.assertIn('Payload Manager is not answering', str(error.exception))
        manager, payloads = self.manager(config=False)
        with self.assertRaises(FlowError) as error:
            payloads.set_autostart(True, ELF)
        self.assertEqual(error.exception.code, 'autostart_unsupported')
        self.assertEqual(manager.uploads, [])

    def test_elf_loader_is_used_when_payload_manager_is_absent(self):
        target = FakeLoader()
        self.addCleanup(target.close)
        self.assertEqual(loader.start_helper('127.0.0.1', ELF, free_port(), target.port), 'elf-loader')
        self.assertTrue(target.done.wait(5))
        self.assertEqual(bytes(target.received), ELF)

    def test_a_web_server_that_is_not_payload_manager_is_skipped(self):
        manager = FakeManager(listing='not a list')
        self.addCleanup(manager.shutdown)
        target = FakeLoader()
        self.addCleanup(target.close)
        self.assertEqual(loader.start_helper('127.0.0.1', ELF, manager.port, target.port), 'elf-loader')
        self.assertEqual(manager.uploads, [])

    def test_elf_loader_does_not_wait_for_payload_stdout_to_close(self):
        target = FakeLoader(keep_open=True)
        self.addCleanup(target.close)
        result = []
        def send():
            result.append(loader.start_helper('127.0.0.1', ELF, free_port(), target.port))
        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        self.assertTrue(target.done.wait(3))
        sender.join(1)
        self.assertFalse(sender.is_alive(), 'Launch must not wait for the helper process to exit')
        self.assertEqual(result, ['elf-loader'])
        self.assertEqual(bytes(target.received), ELF)

    def test_nothing_listening_explains_both_loaders(self):
        with self.assertRaises(FlowError) as error:
            loader.start_helper('127.0.0.1', ELF, free_port(), free_port())
        self.assertEqual(error.exception.code, 'loader_unreachable')
        self.assertIn('Payload Manager', str(error.exception))

    def test_unconfirmed_upload_never_launches_or_falls_back(self):
        manager = FakeManager(upload='ERROR')
        self.addCleanup(manager.shutdown)
        target = FakeLoader()
        self.addCleanup(target.close)
        with self.assertRaises(FlowError) as error:
            loader.start_helper('127.0.0.1', ELF, manager.port, target.port)
        self.assertEqual(error.exception.code, 'loader_failed')
        self.assertFalse(any(path.startswith('/loadpayload:') for _, path in manager.calls))
        self.assertFalse(target.done.wait(.3))

    def test_unconfirmed_launch_is_reported_without_a_second_launch(self):
        manager = FakeManager(launch='ERROR')
        self.addCleanup(manager.shutdown)
        with self.assertRaises(FlowError) as error:
            loader.start_helper('127.0.0.1', ELF, manager.port, free_port())
        self.assertEqual(error.exception.code, 'launch_unconfirmed')
        self.assertEqual(sum(path.startswith('/loadpayload:') for _, path in manager.calls), 1)

    def test_ambiguous_or_unsafe_listing_is_not_launched(self):
        for listing in (['/a/orbit-play.elf', '/b/orbit-play.elf'], ['/data/../etc/orbit-play.elf']):
            manager = FakeManager(listing=listing)
            self.addCleanup(manager.shutdown)
            with self.assertRaises(FlowError) as error:
                loader.start_helper('127.0.0.1', ELF, manager.port, free_port())
            self.assertEqual(error.exception.code, 'loader_failed')
            self.assertFalse(any(path.startswith('/loadpayload:') for _, path in manager.calls))

    def test_ports_are_validated(self):
        self.assertEqual(loader.port_number('', 8084), 8084)
        self.assertEqual(loader.port_number('9090', 8084), 9090)
        for value in ('0', '65536', 'abc', '80 80', '9' * 5000, -1, True):
            with self.assertRaises(FlowError):
                loader.port_number(value, 8084)

    def test_bundled_helper_must_match_its_manifest_and_be_a_ps5_elf(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'resources').mkdir()
            with patch.object(loader, 'ROOT', root):
                with self.assertRaises(FlowError):
                    loader.bundled_helper()
                (root / 'resources/orbit-play.elf').write_bytes(ELF)
                self.assertEqual(loader.bundled_helper(), ELF)
                for invalid in ('[]', 'null', '{broken'):
                    (root / 'resources/helper.json').write_text(invalid)
                    with self.assertRaises(FlowError):
                        loader.bundled_helper()
                (root / 'resources/helper.json').write_text(json.dumps({'sha256': '0' * 64}))
                with self.assertRaises(FlowError):
                    loader.bundled_helper()
                (root / 'resources/helper.json').write_text(json.dumps({'sha256': hashlib.sha256(ELF).hexdigest()}))
                self.assertEqual(loader.bundled_helper(), ELF)
                (root / 'resources/orbit-play.elf').write_bytes(b'\x7fELF\x01\x01' + bytes(100))
                (root / 'resources/helper.json').unlink()
                with self.assertRaises(FlowError):
                    loader.bundled_helper()


if __name__ == '__main__':
    unittest.main()
