"""Start the bundled PS5 helper through Payload Manager or an ELF loader.

Payload Manager is tried first, through its web API; when nothing answers there
the helper is sent to a raw TCP ELF loader. Once a loader accepts the helper,
no other loader is tried and no launch is repeated, so the helper never starts
twice. Nothing else is stopped or removed.

Auto-start is Payload Manager's own Autoload list: only when asked, Orbit Play
adds its helper there or takes it off, and leaves every other entry as it was.
"""
import hashlib
import http.client
import json
from pathlib import Path
import socket
from urllib.parse import quote

from .helper import FlowError
from .i18n import N_, tr
from .runtime import ROOT

MANAGER_PORT = 8084
LOADER_PORT = 9021
NAME = 'orbit-play.elf'
# Payload Manager 0.6's slot for an upload named NAME, apart from one added from a source.
UPLOAD_SLOT = 'local/orbit-play'
# Payload Manager keeps its Autoload list in 4096 bytes; a longer one may not have been read whole.
AUTOLOAD_LIMIT = 3500


class Unavailable(Exception):
    """Nothing usable answered at that port; another method may still work."""


def bundled_helper():
    """The helper ELF shipped with this app, checked against its build manifest."""
    path = ROOT / 'resources' / NAME
    if not path.is_file() and ROOT == Path(__file__).resolve().parent.parent:
        fallback = ROOT.parent / 'app/src/main/assets' / NAME
        if fallback.is_file():
            path = fallback
    if not path.is_file():
        raise FlowError('helper_missing', tr('This app has no PS5 helper. Run make helper from the Orbit Play '
                        'repository root, or use a release build.'))
    data = path.read_bytes()
    manifest = ROOT / 'resources' / 'helper.json'
    if manifest.is_file():
        try:
            metadata = json.loads(manifest.read_text())
            valid = isinstance(metadata, dict) and metadata.get('sha256') == hashlib.sha256(data).hexdigest()
        except (OSError, ValueError):
            valid = False
        if not valid:
            raise FlowError('helper_missing', tr('The included PS5 helper does not match this app. Reinstall Orbit Play.'))
    if len(data) < 64 or data[:6] != b'\x7fELF\x02\x01' or int.from_bytes(data[18:20], 'little') != 62:
        raise FlowError('helper_missing', tr('The included PS5 helper is not a PS5 ELF. Reinstall Orbit Play.'))
    return data


def port_number(value, default):
    if value in (None, ''):
        return default
    if type(value) is int and 1 <= value <= 65535:
        return value
    if isinstance(value, str) and len(value) <= 5 and value.isascii() and value.isdecimal() and 1 <= int(value) <= 65535:
        return int(value)
    raise FlowError('port', tr('Enter a port number from 1 to 65535.'))


class PayloadManager:
    def __init__(self, host, port):
        self.host, self.port = host, port

    def request(self, path, body=None, timeout=15, action=False, content='application/octet-stream'):
        """GET a listing, or POST an action. Since 0.6.0 Payload Manager accepts
        actions only as POST with its request marker; older versions ignore both."""
        connection = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            headers = {'Connection': 'close'}
            if body is not None:
                headers['Content-Type'] = content
            action = action or body is not None
            if action:
                headers['X-PLDMGR-Request'] = '1'
            connection.request('POST' if action else 'GET', path, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read(1024 * 1024 + 1)
            if response.status != 200 or len(data) > 1024 * 1024:
                raise FlowError('loader_failed', tr('Payload Manager did not accept the request.'))
            return data.decode('utf-8', 'replace')
        finally:
            connection.close()

    def listing(self, timeout=15):
        """What Payload Manager stores: 'payloads', the path of each; since 0.6.0 also 'items',
        each with its slot."""
        try:
            data = json.loads(self.request('/list_payloads', timeout=timeout))
        except ValueError:
            raise Unavailable() from None
        payloads = data.get('payloads') if isinstance(data, dict) else None
        if not isinstance(payloads, list) or not all(isinstance(path, str) for path in payloads):
            raise Unavailable()
        if not isinstance(data.get('items'), list):
            data['items'] = []
        return data

    def payloads(self, timeout=15):
        data = self.listing(timeout)
        # Since 0.6.0 each stored payload also has a slot; an upload goes to local/<name>.
        uploaded = [item.get('path') for item in data['items'] if isinstance(item, dict)
                    and item.get('slot') == UPLOAD_SLOT and isinstance(item.get('path'), str)]
        return uploaded if len(uploaded) == 1 else data['payloads']

    def probe(self):
        try:
            self.payloads(timeout=4)
        except (OSError, http.client.HTTPException, FlowError):
            raise Unavailable() from None

    def store(self, data):
        """Keep the helper in Payload Manager's storage, in place of a copy stored before."""
        # Since 0.6.0 an upload under a stored name needs mode=replace; older versions ignore it.
        if self.request('/manage:upload?filename=' + NAME + '&mode=replace', data, timeout=180).strip() != 'OK':
            raise FlowError('loader_failed', tr('Payload Manager did not confirm the upload.'))

    def start(self, data):
        stage = 'upload'
        try:
            self.store(data)
            stage = 'locate'
            matches = [path for path in self.payloads() if path.endswith('/' + NAME)]
            if not matches:
                raise FlowError('loader_failed', tr('The uploaded helper was not listed by Payload Manager. '
                                'Check Payload Manager on the PS5 before trying again.'))
            if len(matches) != 1:
                raise FlowError('loader_failed', tr('Payload Manager lists more than one Orbit Play helper. '
                                'Start it from Payload Manager on the PS5.'))
            target = matches[0]
            parts = target.split('/')
            if (not target.startswith('/') or len(target) > 1024 or any(ord(c) < 32 or c == '\\' for c in target)
                    or any(part in ('.', '..') for part in parts)):
                raise FlowError('loader_failed', tr('Payload Manager returned an invalid helper path.'))
            stage = 'launch'
            if self.request('/loadpayload:' + '/'.join(quote(part, safe='') for part in parts), action=True).strip() != 'OK':
                raise FlowError('launch_unconfirmed', '')
        except (OSError, http.client.HTTPException, FlowError, Unavailable) as error:
            if stage == 'launch':
                # Never send a second launch: the first one may have started the helper.
                raise FlowError('launch_unconfirmed', tr('Payload Manager received the helper but did not confirm '
                                'starting it. Check Payload Manager on the PS5 before trying again.')) from None
            if isinstance(error, FlowError):
                raise
            raise FlowError('loader_failed', tr('Payload Manager stopped responding while receiving the helper. '
                            'Nothing was started. Check the PS5, then try again.')) from None


    def stop(self, pid):
        """End one process the way Payload Manager's own Stop does: the helper exits cleanly on
        its request and is only forced after a moment."""
        try:
            reply = json.loads(self.request(f'/process_kill?pid={int(pid)}', action=True, timeout=15))
        except (OSError, http.client.HTTPException, ValueError, FlowError):
            reply = None
        if not isinstance(reply, dict) or reply.get('ok') is not True:
            raise FlowError('replace_manual', tr('Payload Manager could not stop the running helper. {how}', how=tr(STOP_BY_HAND)))

    # Auto-start: Payload Manager's Autoload starts each payload on its list when the jailbreak
    # loads it. The list names payloads by file name or, since 0.6.0, by slot; !N lines are pauses.

    def autoload(self):
        """Whether Payload Manager's Autoload is on, and its list in order."""
        try:
            data = json.loads(self.request('/get_config', timeout=8))
        except (ValueError, FlowError):
            data = None
        if (not isinstance(data, dict) or type(data.get('AUTOLOAD_ENABLED')) is not bool
                or not isinstance(data.get('AUTOLOAD_LIST'), str)):
            raise FlowError('autostart_unsupported', tr('Payload Manager on this PS5 did not show its Autoload setting. '
                            'Update Payload Manager, then try again.'))
        entries = [entry.strip() for entry in data['AUTOLOAD_LIST'].split(',')]
        return data['AUTOLOAD_ENABLED'], [entry for entry in entries if entry]

    def _autostart(self, enabled, entries, listing):
        if not any(names_helper(entry, listing) for entry in entries):
            return 'off'
        return 'on' if enabled else 'listed'

    def autostart(self):
        """'on' when Payload Manager starts the helper by itself, 'listed' when the helper is on its
        Autoload list while Autoload is turned off there, otherwise 'off'."""
        try:
            enabled, entries = self.autoload()
            return self._autostart(enabled, entries, self.listing(timeout=8))
        except (OSError, http.client.HTTPException, Unavailable):
            raise FlowError('autostart_unavailable', self._not_answering()) from None

    def _not_answering(self):
        return tr('Payload Manager is not answering on this PS5 (port {port}). Auto-start is set through '
                  'Payload Manager: load the jailbreak and Payload Manager, then try again.', port=self.port)

    def set_autostart(self, on, data=None):
        """Put the helper on Payload Manager's Autoload list, or take it off. Every other entry
        and pause stays, in its order. Returns autostart() as read back afterwards."""
        try:
            enabled, entries = self.autoload()
            listing = self.listing(timeout=8)
            mine = [entry for entry in entries if names_helper(entry, listing)]
            others = [entry for entry in entries if entry not in mine]
            # Autoload that is turned off is only turned on when the helper is all it would start.
            enable = on and not enabled and all(entry.startswith('!') for entry in others)
            if (on and not mine) or (not on and mine) or enable:
                # The whole list is sent back, so it must be one this app read whole and can repeat.
                if len(','.join(entries)) > AUTOLOAD_LIMIT or not all(map(repeatable, entries)):
                    raise FlowError('autostart_manual', tr(
                        'Orbit Play can’t safely change this PS5’s Autoload list. Add orbit-play.elf to Autoload in '
                        'Payload Manager on the PS5 instead.') if on else tr(
                        'Orbit Play can’t safely change this PS5’s Autoload list. Remove orbit-play.elf from Autoload in '
                        'Payload Manager on the PS5 instead.'))
            if on and (not mine or NAME in mine or UPLOAD_SLOT in mine):
                # What Autoload starts must be this app's helper, not one stored by an older app.
                try:
                    self.store(data)
                except FlowError:
                    raise FlowError('autostart_failed', tr('Payload Manager did not take the helper, so nothing was '
                                    'changed. Check Payload Manager on the PS5, then try again.')) from None
            if on and not mine:
                listing = self.listing(timeout=8)
                if not any(path.endswith('/' + NAME) for path in listing['payloads']):
                    raise FlowError('autostart_failed', tr('Payload Manager did not list the helper it was sent, so '
                                    'nothing was changed. Check Payload Manager on the PS5, then try again.'))
                slots = [item.get('slot') for item in listing['items'] if isinstance(item, dict)]
                # Before 0.6.0 the list holds file names; since then a file name still works.
                entries = entries + [UPLOAD_SLOT if UPLOAD_SLOT in slots else NAME]
            elif not on:
                entries = others
            if (on and not mine) or (not on and mine) or enable:
                # As Payload Manager's own page sends it: compact, with the list last.
                body = {'AUTOLOAD_ENABLED': True} if enable else {}
                body['AUTOLOAD_LIST'] = ','.join(entries)
                try:
                    self.request('/set_config', json.dumps(body, separators=(',', ':')).encode('ascii'),
                                 content='application/json')
                except FlowError:
                    raise FlowError('autostart_failed', tr('Payload Manager did not save the change. Check Payload '
                                    'Manager on the PS5, then try again.')) from None
            # Versions before 0.6.0 answer OK whatever happened: only what is read back counts.
            enabled, entries = self.autoload()
            state = self._autostart(enabled, entries, self.listing(timeout=8))
            if (state == 'off') == on:
                raise FlowError('autostart_failed', tr('Payload Manager did not keep the change. Check Payload Manager '
                                'on the PS5, then try again.'))
            return state
        except (OSError, http.client.HTTPException, Unavailable):
            raise FlowError('autostart_unavailable', self._not_answering()) from None


def names_helper(entry, listing):
    """Whether an entry of the Autoload list is Orbit Play's helper: by its file name, its path
    or, since Payload Manager 0.6.0, the slot of a stored copy."""
    if entry in (NAME, UPLOAD_SLOT) or entry.endswith('/' + NAME):
        return True
    return any(isinstance(item, dict) and item.get('slot') == entry and isinstance(item.get('path'), str)
               and item['path'].endswith('/' + NAME) for item in listing['items'])


def repeatable(entry):
    """An Autoload entry that every Payload Manager version reads back as it was sent: versions
    before 0.6.0 read the list up to the next quote, and none takes other than plain text."""
    return 0 < len(entry) <= 255 and all(32 <= ord(c) < 127 and c not in '"\\' for c in entry)


# How to stop a running helper when the app can't.
STOP_BY_HAND = N_('Stop orbit-play.elf in Payload Manager, or fully restart the PS5 (not Rest Mode) and reload '
                  'the jailbreak. Then choose Start helper on PS5.')


def send_to_loader(host, port, data):
    """Send a raw ELF the way PS5 ELF loaders expect: the bytes, then close."""
    try:
        connection = socket.create_connection((host, port), timeout=4)
    except OSError:
        raise Unavailable() from None
    try:
        connection.settimeout(30)
        connection.sendall(data)
        connection.shutdown(socket.SHUT_WR)
        # ELF loaders may pass this socket to the running payload as stdio.
        # EOF is not an acknowledgement: the service checks /v1/health instead.
    except OSError:
        raise FlowError('launch_unconfirmed', tr('The ELF loader connection ended without confirming the helper. '
                        'Check the PS5, then choose Find console before trying another launch.')) from None
    finally:
        connection.close()


def start_helper(host, data, manager_port=MANAGER_PORT, loader_port=LOADER_PORT):
    """Send the helper with the first loader that answers. Returns the method used."""
    manager = PayloadManager(host, manager_port)
    try:
        manager.probe()
    except Unavailable:
        try:
            send_to_loader(host, loader_port, data)
        except Unavailable:
            raise FlowError('loader_unreachable', tr('Neither Payload Manager (port {manager_port}) nor an ELF loader (port {loader_port}) answered at {host}. Load the jailbreak and open Payload Manager on the PS5, or enable an ELF loader, then try again.', manager_port=manager_port, loader_port=loader_port, host=host)) from None
        return 'elf-loader'
    manager.start(data)
    return 'payload-manager'
