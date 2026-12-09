import base64
from collections import deque
import hashlib
import json
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import webbrowser

from . import __version__
from . import i18n, link, loader, updater, updates
from .controller_check import Probe
from .helper import PORT as HELPER_PORT, FlowError, Helper, lan_address
from .i18n import N_, tr
from .runtime import ROOT, check_command, engine_command
from .settings import defaults, validate

# Firmware this beta has been checked on with real hardware. Others may work.
TESTED_FIRMWARE = ('13.60',)
DIAGNOSTICS = N_('Export diagnostics from Console setup → Profile & connection options')
LINK_KEY = re.compile(r'[A-Za-z0-9+/]{43}=')
# Set up from anywhere: the console's home address is unknown until the PS5 reports it, and
# requests go through Orbit Link meanwhile; this stands in and is never connected to.
LINK_PLACEHOLDER = '10.255.255.254'
# Diagnostics. Events are fixed names with numbers; the same shapes are required of what is read
# back from the state folder, and of each line of the helper's own log.
EVENT_NAME = re.compile(r'[a-z][a-z0-9_-]{0,39}')
EVENT_NUMBERS = {'native_code': (-2 ** 31, 2 ** 32 - 1), 'registry_key': (0, 0x7fffffff), 'preparation_step': (0, 10)}
VERSION = re.compile(r'[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?')
EARLIER_EVENTS = 400
HELPER_LOG_LINE = re.compile(r'\[[0-9]{1,12}\] [A-Za-z0-9 .,:;()_+-]{1,200}')
# Never an address or anything as long as a key, whatever a helper sends.
HELPER_LOG_PRIVATE = re.compile(r'(?:[0-9]{1,3}\.){3}[0-9]{1,3}|[A-Za-z0-9_+-]{33,}')
HELPER_LOG_LINES = 600
# Saved for each PS5 besides its pairings: a name the user gave it, this computer's key there and
# the profile last seen on it; and the game its streams start in.
PER_CONSOLE = ('name', 'token', 'identity', 'game')
CONSOLE_NAME = 40
KEY = re.compile(r'[0-9a-f]{64}')
# Games a stream can start in, as the PS5 lists them.
TITLE = re.compile(r'[A-Z]{4}[0-9]{5}')
GAMES = 300
GAME_NAME = 128


def identity(status):
    try:
        raw = base64.b64decode(status['account_id'], validate=True)
        if len(raw) != 8 or type(status['user_id']) is not int:
            raise ValueError()
        return hashlib.sha256(raw + str(status['user_id']).encode()).hexdigest()
    except (KeyError, ValueError, TypeError):
        raise FlowError('protocol', tr('The helper returned invalid user information.')) from None


def saved_events(lines):
    """Events of earlier runs as read from the state folder: only the fields this app writes,
    in the shapes it writes them."""
    events = []
    for line in lines:
        moment, operation, result = line.get('time'), line.get('operation'), line.get('result')
        if (type(moment) is not int or not 0 <= moment < 10 ** 11
                or not isinstance(operation, str) or not EVENT_NAME.fullmatch(operation)
                or not isinstance(result, str) or not EVENT_NAME.fullmatch(result)):
            continue
        event = {'time': moment, 'operation': operation, 'result': result}
        for name, (low, high) in EVENT_NUMBERS.items():
            if type(line.get(name)) is int and low <= line[name] <= high:
                event[name] = line[name]
        if isinstance(line.get('code'), str) and EVENT_NAME.fullmatch(line['code']):
            event['code'] = line['code']
        if isinstance(line.get('version'), str) and len(line['version']) <= 48 and VERSION.fullmatch(line['version']):
            event['version'] = line['version']
        events.append(event)
    return events


def console_name(value, limit=CONSOLE_NAME):
    """A name from the user or the PS5, for a list: one short line of plain text."""
    if not isinstance(value, str):
        return ''
    value = ' '.join(value.split())
    return value[:limit] if value.isprintable() else ''


def saved_consoles(value):
    """The saved PS5s other than the selected one, as read from the state folder: a home network
    address each, with only the fields this app writes."""
    consoles = {}
    for host, record in value.items() if isinstance(value, dict) else ():
        try:
            valid = isinstance(record, dict) and lan_address(host) == host
        except FlowError:
            valid = False
        if not valid:
            continue
        kept = {key: record[key] for key in ('token', 'identity')
                if isinstance(record.get(key), str) and KEY.fullmatch(record[key])}
        if console_name(record.get('name')):
            kept['name'] = console_name(record['name'])
        if isinstance(record.get('game'), str) and TITLE.fullmatch(record['game']):
            kept['game'] = record['game']
        consoles[host] = kept
    return consoles


class Service:
    def __init__(self, store, helper_factory=Helper, latest_release=updates.fetch_latest,
                 open_url=webbrowser.open, clock=time.time, link_node=None):
        self.store, self.helper_factory = store, helper_factory
        self.latest_release, self.open_url, self.clock = latest_release, open_url, clock
        self.saved = store.load()
        try:
            self.preferences = validate(self.saved.get('settings', {}))
        except FlowError:
            self.preferences = defaults()
        # Login passcodes typed during this run, per PS5 profile; never saved.
        self.passcodes = {}
        self.passcode_player = None
        # Set with passcode_player under self.lock, so an answer always restarts the deadline.
        self.passcode_answered = False
        self.connect_timeout = 25
        # The update watcher saves too; one write at a time, each of the latest state.
        self.save_lock = threading.Lock()
        self.updates_stop = threading.Event()
        self.updates_checking = threading.Lock()
        if not isinstance(self.saved.get('updates'), dict):
            self.saved['updates'] = {'enabled': True}
        if 'consoles' in self.saved:
            self.saved['consoles'] = saved_consoles(self.saved['consoles'])
        # The interface language: one chosen in the app, or else the computer's own
        # (follow_system), which the app's start sets once it knows it.
        self.system_language = None
        if self.saved.get('language') in i18n.CODES:
            i18n.set_language(self.saved['language'])
        self.helper = self.status = self.preview = None
        # The connected PS5's installed games (None until asked), the one this play still has
        # to start, and whether this play's stream ever opened.
        self.games = None
        self.game_pending = None
        self.stream_connected = False
        # What a shortcut asks of its one play (--play), and how the app closes after it.
        self.game_once = None
        self.power_off_once = False
        self.after_shortcut = None
        self.protocol = 0
        self.helper_version = None
        self.firmware = None
        self.live_repair = None
        self.setup_available = False
        self.state = {'stage': 'find', 'host': self.saved.get('host', ''), 'message': ''}
        self.lock = threading.RLock()
        self.busy = False
        self.player = None
        self.session_proof = None
        self.session_renew_at = 0
        self.cancel = threading.Event()
        # Installing a newer release: where this copy lives, and how to quit so it can be replaced.
        self.update_target = updater.install_target()
        self.quit_app = None
        self.updating = False
        self.events = deque(maxlen=80)
        self.started = time.monotonic()
        # Events are also kept in the state folder, so the diagnostics file can explain a failure
        # after the app was closed: what earlier runs recorded, then a line for this start.
        self.earlier_events = saved_events(store.load_events())[-EARLIER_EVENTS:]
        self.started_at = int(clock())
        store.append_event({'time': self.started_at, 'operation': 'app', 'result': 'started', 'version': __version__})
        # Play away from home: Orbit Link's node on this computer, started when needed.
        self.link_node = link_node if link_node is not None else link.Node(store.path / 'link')
        self.link_available = False
        # 'home' when the helper answered on the local network, 'away' through Orbit Link.
        self.route = None
        self.link_peer = None
        self.link_watching = threading.Lock()
        # The controller check, running only while the Controls screen shows it.
        self.probe = Probe(check_command)

    def _save(self):
        with self.save_lock:
            self.store.save(self.saved)

    def snapshot(self):
        with self.lock:
            return dict(self.state, busy=self.busy, settings=dict(self.preferences),
                        paired=bool(self.saved.get('registration')),
                        version=__version__, helper_version=self.helper_version,
                        firmware=self.firmware, firmware_tested=self.firmware in TESTED_FIRMWARE,
                        can_prepare=self.setup_available and self.protocol >= 2 and self.status is not None and self.helper_version == __version__,
                        can_restore=self.protocol >= 2 and self.status is not None and self.helper_version == __version__,
                        cancellable=self.busy and (self.updating or self.state['stage'] in ('pairing', 'connecting', 'passcode', 'playing', 'reconnecting')),
                        loader=self.loader_ports(), update_check=self.updates_enabled(),
                        update=self.update_available(), link=self.link_snapshot(),
                        self_update=self.update_target is not None and updater.package_tag() is not None,
                        consoles=self.consoles_snapshot(), autostart=self._autostart_state(),
                        games=list(self.games or []), game=self._chosen_game(), language=i18n.language())

    def record(self, operation, result, native=None, key=None, step=None, code=None):
        # Callers supply fixed identifiers, never exception text or connection data.
        event = {'seconds': int(time.monotonic() - self.started), 'operation': operation, 'result': result}
        if type(native) is int:
            event['native_code'] = native
        if type(key) is int and 0 <= key <= 0x7fffffff:
            event['registry_key'] = key
        if type(step) is int and 0 <= step <= 10:
            event['preparation_step'] = step
        # Why an action failed: the error's own fixed name, such as connect_timeout.
        if isinstance(code, str) and EVENT_NAME.fullmatch(code):
            event['code'] = code
        with self.lock:
            self.events.append(event)
        saved = dict(event, time=int(self.clock()))
        del saved['seconds']
        self.store.append_event(saved)

    def _helper_log(self):
        """The helper's own log of what it did, with times, for the diagnostics file: only from a
        trusted helper of this version, and only lines in the shape the helper writes."""
        with self.lock:
            helper = self.helper if self.status is not None and self.helper_version == __version__ else None
        if helper is None:
            return []
        try:
            # Its own connection with a short wait, so saving diagnostics never holds up a stream.
            reader = self.helper_factory(helper.host, helper.token)
            reader.via, reader.timeout = getattr(helper, 'via', None), 3
            text = reader.request('GET', '/v1/log', limit=200000).get('log')
        except Exception:
            return []
        if not isinstance(text, str):
            return []
        return [line for line in text.split('\n')
                if HELPER_LOG_LINE.fullmatch(line) and not HELPER_LOG_PRIVATE.search(line)][-HELPER_LOG_LINES:]

    def diagnostics(self):
        helper_log = self._helper_log()
        with self.lock:
            return {'app': 'Orbit Play', 'version': __version__, 'helper_protocol': self.protocol,
                    'helper_version': self.helper_version, 'firmware': self.firmware,
                    'tested_firmware': list(TESTED_FIRMWARE),
                    'settings': dict(self.preferences), 'started_at': self.started_at,
                    'events': list(self.events), 'earlier_events': list(self.earlier_events),
                    'helper_log': helper_log, 'hardware_verified': False}

    def error(self, error):
        with self.lock:
            self.state.update(error=None if error.code == "cancelled" else error.code, message=str(error))
            if error.code == 'locked':
                self.state['stage'] = 'trust'
            elif error.code == 'recovery_required':
                self.state['stage'] = 'recovery'
            elif error.code == 'remote_play_disabled':
                self.state['stage'] = 'setup'
            elif error.code == 'activation_required':
                self.state['stage'] = 'activation'
            elif error.code == 'setup_unavailable':
                self.state['stage'] = 'setup_unavailable'
            elif self.state['stage'] in ('connecting', 'passcode', 'playing', 'reconnecting'):
                self.state['stage'] = 'ready' if self.saved.get('registration') else 'pair'
            elif self.state['stage'] == 'pairing':
                self.state['stage'] = 'pair'

    def start(self, action, values):
        if action in ('passcode', 'update_check', 'open_update', 'controller_open', 'controller_close', 'controller_rumble', 'language'):
            # These answer or configure the running app, so they never wait for it.
            getattr(self, action)(values)
            return
        with self.lock:
            if action == 'stop':
                if self.snapshot()['cancellable']:
                    self.cancel.set()
                    self.state['message'] = tr('Stopping…')
                return
            if self.busy:
                raise FlowError('busy', tr('Wait for the current operation to finish.'))
            if action not in ('find', 'launch', 'replace', 'update_app', 'trust', 'pair', 'play', 'forget', 'change', 'settings', 'review', 'prepare', 'restore',
                              'link_setup', 'link_off', 'link_join', 'rename', 'remove', 'autostart', 'game', 'shortcut'):
                raise FlowError('action', tr('Unknown action.'))
            if action == 'settings':
                # Report invalid settings to the screen that sent them.
                validate(self.preferences | values)
            self.busy = True
            self.cancel.clear()
            self.state.update(error=None, message='')
            if action == 'review':
                self.state['preparation'] = None
                self.preview = None
        threading.Thread(target=self._run, args=(action, values), daemon=True).start()

    def _run(self, action, values):
        try:
            getattr(self, action)(values)
            self.record(action, 'ok')
        except FlowError as error:
            self.error(error)
            self.record(action, 'stopped' if error.code == 'cancelled' else 'failed', getattr(error, 'native', None),
                        code=error.code)
            if error.code != 'cancelled' and self.protocol >= 2 and self.helper:
                try:
                    diagnostic = self.helper.request('GET', '/v1/diagnostics')
                    self.record('helper_pair', 'diagnostic', diagnostic.get('native_code'))
                    self.record('helper_preparation', 'diagnostic', diagnostic.get('preparation_native_code'),
                                diagnostic.get('preparation_key'), diagnostic.get('preparation_step'))
                    if 'live_native_code' in diagnostic:
                        self.record('helper_live', 'diagnostic', diagnostic.get('live_native_code'), step=diagnostic.get('live_step'))
                except Exception:
                    pass
        except Exception:
            self.error(FlowError('internal', tr('Orbit Play could not finish. Find the console again and retry.')))
            self.record(action, 'internal')
        finally:
            with self.lock:
                self.busy = False

    def check_cancel(self):
        if self.cancel.is_set():
            raise FlowError('cancelled', tr('Stopped. Ready to try again.'))

    # Saved PS5s. The selected one is saved at the top level, where the only one always was; the
    # others wait under 'consoles', by address. Pairings of all of them are under 'registrations'.

    def _console_records(self):
        records = self.saved.get('consoles')
        return records if isinstance(records, dict) else {}

    def _saved_token(self, host):
        """This computer's key for the PS5 at host, or '' when it has none."""
        record = self.saved if self.saved.get('host') == host else self._console_records().get(host)
        token = record.get('token') if isinstance(record, dict) else None
        return token if isinstance(token, str) else ''

    def _select(self, host):
        """Make the PS5 at host the selected one in what is saved. The one selected before stays
        in the list of saved PS5s. Nothing is written to the state folder here."""
        current = self.saved.get('host')
        if current == host:
            return
        records = dict(self._console_records())
        if isinstance(current, str) and current:
            records[current] = {key: self.saved[key] for key in PER_CONSOLE
                                if isinstance(self.saved.get(key), str) and self.saved[key]}
        record = records.pop(host, {})
        for key in PER_CONSOLE + ('registration',):
            self.saved.pop(key, None)
        self.saved.update(record, host=host)
        registrations = self.saved.get('registrations')
        if isinstance(registrations, dict):
            self.saved['registration'] = registrations.get(host + ':' + record.get('identity', ''))
        if records:
            self.saved['consoles'] = records
        else:
            self.saved.pop('consoles', None)

    def consoles_snapshot(self):
        """The saved PS5s for the list on the Find step: where each one is and what it is called,
        never this computer's keys for them."""
        registrations = self.saved.get('registrations')
        registrations = registrations if isinstance(registrations, dict) else {}
        link_saved = self._any_link()
        selected = self.saved.get('host')
        records = [(selected, self.saved)] if isinstance(selected, str) and selected else []
        rows = []
        for host, record in records + list(self._console_records().items()):
            signature = record.get('identity')
            registration = registrations.get(host + ':' + signature) if isinstance(signature, str) else None
            paired = isinstance(registration, dict)
            rows.append({'host': host, 'name': console_name(record.get('name')),
                         'console_name': console_name(registration.get('nickname')) if paired else '',
                         'selected': host == selected, 'paired': paired,
                         'away': link_saved is not None and link_saved.get('host') == host})
        return rows

    def _saved_console(self, values):
        """The address in values, when it is one of the saved PS5s."""
        host = values.get('host')
        if not isinstance(host, str) or not host or (self.saved.get('host') != host and host not in self._console_records()):
            raise FlowError('console', tr('That PS5 is not saved on this computer.'))
        return host

    def rename(self, values):
        """Give a saved PS5 a name of the user's own, or with an empty name take it away."""
        host, name = self._saved_console(values), values.get('name', '')
        if not isinstance(name, str) or not name.isprintable() or len(' '.join(name.split())) > CONSOLE_NAME:
            raise FlowError('name', tr('Use a name of up to {console_name} characters.', console_name=CONSOLE_NAME))
        name = ' '.join(name.split())
        if self.saved.get('host') == host:
            record = self.saved
        else:
            record = dict(self._console_records()[host])
            self.saved['consoles'] = dict(self._console_records(), **{host: record})
        if name:
            record['name'] = name
        else:
            record.pop('name', None)
        self._save()
        with self.lock:
            self.state['message'] = tr('Name saved.') if name else tr('Name removed.')

    def remove(self, values):
        """Take one saved PS5 off this computer: its trust, its pairings and its name. The others stay."""
        host = self._saved_console(values)
        selected = self.saved.get('host') == host
        with self.lock:
            self.state['message'] = tr('Removing this PS5…')
        self._forget_on_console(host, self._saved_token(host))
        link_saved = self._any_link()
        if link_saved is not None and link_saved.get('host') == host:
            self._link_leave(True)
            self.saved.pop('link', None)
        registrations = self.saved.get('registrations')
        if isinstance(registrations, dict):
            self.saved['registrations'] = {key: value for key, value in registrations.items()
                                           if not key.startswith(host + ':')}
        states = self.saved.get('autostart')
        if isinstance(states, dict):
            self.saved['autostart'] = {key: value for key, value in states.items() if key != host}
        if selected:
            for key in PER_CONSOLE + ('host', 'registration'):
                self.saved.pop(key, None)
        else:
            records = {key: value for key, value in self._console_records().items() if key != host}
            if records:
                self.saved['consoles'] = records
            else:
                self.saved.pop('consoles', None)
        self._save()
        if selected or (self.helper is not None and self.helper.host == host):
            self.change(values)
        with self.lock:
            self.state['message'] = tr('That PS5 was removed from this computer.')

    # A computer trusted once stays trusted: with the trust code, the PS5 gives this computer a
    # key of its own and keeps it, so a restarted helper does not ask for a new code.

    def _home_key(self):
        """This computer's own key from the PS5 that just took its trust code, or None."""
        try:
            key = self.helper.request('POST', '/v1/trust/key').get('key')
        except FlowError as error:
            self.record('trust_key', 'failed', code=error.code)
            return None
        if not isinstance(key, str) or not KEY.fullmatch(key):
            self.record('trust_key', 'failed', code='protocol')
            return None
        return key

    def _remember_trust(self):
        """Right after the trust code was accepted. False when the PS5 could not save this
        computer: the code's own token then works until the helper restarts, as before."""
        host = self.helper.host
        if host == LINK_PLACEHOLDER:
            return False
        key = self._home_key()
        self._select(host)
        if key:
            self.saved['token'] = key
            if self.route != 'away':
                # Through Orbit Link the PS5 takes only the code's token or an away key; the
                # key for home waits for home.
                self.helper.token = key
        link_saved = self.saved_link(host)
        if link_saved is not None:
            # The key for play away from home may be gone as well, as after Forget computers on the PS5.
            try:
                away_key = self.helper.link('POST', 'key').get('key')
            except FlowError:
                away_key = None
            if isinstance(away_key, str) and KEY.fullmatch(away_key):
                link_saved['token'] = away_key
            else:
                self.record('link_key', 'failed')
        self._save()
        return key is not None

    def _forget_on_console(self, host, token):
        """Ask the PS5 at host to drop this computer's key. That works on its own network while its
        helper runs; otherwise the PS5 keeps a key nothing uses until Forget computers there."""
        if not token:
            return
        try:
            helper = self.helper_factory(host, token)
            helper.timeout = 2
            helper.request('POST', '/v1/trust/forget')
        except FlowError as error:
            self.record('trust_forget', 'failed', code=error.code)

    def find(self, values):
        host = lan_address(values.get('host', ''))
        token = self._saved_token(host)
        self.helper = self.helper_factory(host, token)
        self.status = self.preview = None
        self.protocol = 0
        self.helper_version = self.firmware = self.live_repair = None
        self.games = None
        self.setup_available = False
        away = self.saved_link(host) is not None
        if away:
            # Away from home the local address never answers; don't wait long for it.
            self.helper.timeout = 2
        with self.lock:
            self.state.update(stage='find', host=host, user=None, preparation=None)
        self.route = 'home'
        try:
            self.refresh()
        except FlowError as error:
            if error.code != 'unreachable':
                raise
            self.route = None
            missing = FlowError('unreachable', tr('No Orbit Play helper answered at this address. Choose Start helper on '
                                'PS5 to send it, or run orbit-play.elf with your payload loader.'))
            if not away:
                raise missing from None
            try:
                self.find_away(host)
            except FlowError as away_error:
                # Something answered at home, but the PS5 isn't online: its helper isn't running.
                if getattr(error, 'refused', False) and away_error.code == 'away_offline':
                    raise missing from None
                raise
            return
        finally:
            self.helper.timeout = 6

    # Play away from home

    def _any_link(self):
        """This computer's Orbit Link setup, whichever saved PS5 it is for. There is one at a time."""
        saved = self.saved.get('link')
        if not isinstance(saved, dict) or not isinstance(saved.get('key'), str) or not LINK_KEY.fullmatch(saved['key']):
            return None
        return saved

    def saved_link(self, host=None):
        """This computer's Orbit Link setup for the console at host (the selected one by default)."""
        saved = self._any_link()
        if saved is None:
            return None
        return saved if saved.get('host') == (host if host is not None else self.saved.get('host')) else None

    def link_snapshot(self):
        saved = self.saved_link()
        info = {'available': self.link_available, 'configured': saved is not None, 'route': self.route,
                # Set up for another saved PS5: turning it on for this one moves it here.
                'elsewhere': saved is None and self._any_link() is not None}
        peer = self.link_peer if saved else None
        if peer is not None:
            rtt = peer.get('rtt_ms')
            info.update(online=peer.get('online') is True,
                        path=peer.get('path') if peer.get('path') in ('direct', 'relay') else None,
                        rtt_ms=rtt if type(rtt) is int and 0 <= rtt < 100000 else None)
        return info

    def start_link(self):
        """Starts Orbit Link on this computer if it is set up, so the PS5 is found quickly away from home."""
        if self.saved_link():
            try:
                self._link_running()
            except FlowError:
                self.record('link_start', 'failed')

    def _link_running(self):
        self.link_node.start()
        if self.link_watching.acquire(blocking=False):
            threading.Thread(target=self._watch_link, daemon=True).start()

    def _watch_link(self):
        try:
            while not self.updates_stop.is_set() and self.link_node.running():
                saved = self.saved_link()
                try:
                    self.link_peer = link.peer(self.link_node.status(), saved['key']) if saved else None
                except FlowError:
                    self.link_peer = None
                self.updates_stop.wait(2)
        finally:
            self.link_peer = None
            self.link_watching.release()

    def _link_forwards(self, key):
        status = self.link_node.status()
        complete, failed = link.forwarded(status, key)
        if not complete:
            self.link_node.act('add-forward', {'peer': key, 'preset': 'remote-play'})
            # The node's status shows new forwards within a quarter of a second.
            deadline = time.monotonic() + 2
            while True:
                complete, failed = link.forwarded(self.link_node.status(), key)
                if complete or time.monotonic() >= deadline:
                    break
                time.sleep(.1)
        if failed or not complete:
            ports = ', '.join(str(port) for port in failed) or 'Remote Play'
            raise FlowError('link_ports', tr('Another program on this computer is using a Remote Play port ({ports}). Close it, then try again.', ports=ports))

    def find_away(self, host):
        """Reach the console through Orbit Link, with the trust and pairing made at home."""
        if self.helper is not None:
            self.helper.timeout = 6
        saved = self.saved_link(host)
        if saved is None:
            raise FlowError('not_found', tr('No saved PS5 was found at this address.'))
        with self.lock:
            self.state['message'] = tr('Not on your home network. Connecting through Orbit Link…')
        self._link_reach(saved['key'])
        self.helper.via = ('127.0.0.1', HELPER_PORT)
        if isinstance(saved.get('token'), str):
            self.helper.token = saved['token']
        self.route = 'away'
        self._link_forwards(saved['key'])
        self._refresh_through_link()

    def _refresh_through_link(self):
        # The tunnel can take a moment to carry its first connection, for example
        # while the PS5 still sends to where this computer used to be.
        for attempt in range(12):
            self.check_cancel()
            try:
                self.refresh()
                return
            except FlowError as error:
                if error.code not in ('unreachable', 'busy', 'link_busy') or attempt == 11:
                    raise
            self.cancel.wait(1)

    def _link_reach(self, key):
        """Waits for a working Orbit Link path to the PS5 with this key, then forwards its ports.

        While the server sees the PS5 online, a direct path is still being found: on a network
        that gives each destination a new port at random, as some mobile carriers do, the two
        devices find each other by guessing, which took 19–25 s in five runs of tests/away and
        once more than 30 s, so that wait gets a minute rather than half of one."""
        self._link_running()
        started = time.monotonic()
        told = False
        while True:
            self.check_cancel()
            status = self.link_node.status()
            peer = link.peer(status, key)
            waited = time.monotonic() - started
            # The server refreshes who is online at each device's check-in (every 25 seconds),
            # so a list from a node that just started can still be stale.
            settled = time.monotonic() - self.link_node.started >= 26
            if peer and peer.get('online') and peer.get('path') in ('direct', 'relay'):
                break
            server = status.get('server', {}).get('state')
            # The device list arrives once connected; a PS5 missing from it then is not coming back.
            if server == 'removed' or (settled and server == 'connected' and not peer):
                raise FlowError('link_removed', tr('This computer is no longer in your PS5’s Orbit Link network. At home, '
                                'turn on play away from home again in Console setup.'))
            # Connected to the server, which does not see the PS5: it is off, or its helper isn't running.
            if settled and server == 'connected' and not (peer and peer.get('online')):
                raise FlowError('away_offline', tr('Your PS5 isn’t online for play away from home. Keep it on (not in '
                                'Rest Mode), connected to the internet, with the Orbit Play helper running.'))
            online = bool(peer and peer.get('online'))
            if online and waited >= 20 and not told:
                told = True
                with self.lock:
                    self.state['message'] = tr('Still connecting to your PS5 through Orbit Link. On some networks, '
                                               'such as mobile data, this takes up to a minute.')
            if waited >= (60 if online else 30):
                if online:
                    raise FlowError('away_blocked', tr('Orbit Link sees your PS5 but could not connect to it directly. '
                                    'This network or your home router blocks direct connections; try another network.'))
                raise FlowError('away_unreachable', tr('Orbit Link could not reach its server. Check this computer’s '
                                'internet connection.'))
            self.cancel.wait(.5)
        self._link_forwards(key)

    def link_join(self, values):
        """From anywhere, without being home first: join the PS5's Orbit Link network with
        the away code from its page, then trust it with its trust code, all through Orbit Link."""
        code, trust, server = values.get('code', ''), values.get('trust', ''), values.get('server', '')
        if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9-]{4,31}', code.strip()):
            raise FlowError('link_field', tr('Enter the away code shown on your PS5, such as ABCD-EFGH.'))
        if not isinstance(trust, str) or not re.fullmatch(r'[0-9]{6}', trust.strip()):
            raise FlowError('code', tr('Enter the six-digit trust code shown on your PS5.'))
        if not isinstance(server, str) or len(server) > 159:
            raise FlowError('link_field', tr('Check the Orbit Link server address.'))
        server = server.strip() or link.PUBLIC_SERVER
        if not re.fullmatch(r'https?://[A-Za-z0-9.:\[\]-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?', server):
            raise FlowError('link_field', tr('Enter the server as https://, followed by its name.'))
        with self.lock:
            self.state.update(stage='find', user=None, preparation=None, message=tr('Joining your PS5’s Orbit Link network…'))
        self._link_running()
        if self.link_node.status().get('configured'):
            self.link_node.act('leave', {})  # this computer moves to the PS5's network
        if not self.link_node.act('setup', {'server': server, 'code': code.strip()}):
            raise FlowError('link_join', tr('That away code didn’t work. Each code works once, for 30 minutes: get a new '
                            'one on the PS5’s Orbit Play page.'))
        deadline = time.monotonic() + 15
        while True:
            self.check_cancel()
            consoles = [p for p in self.link_node.status().get('peers') or [] if p.get('kind') == 'ps5']
            if consoles and isinstance(consoles[0].get('key'), str) and LINK_KEY.fullmatch(consoles[0]['key']):
                key = consoles[0]['key']
                break
            if time.monotonic() >= deadline:
                raise FlowError('link_join', tr('This computer joined Orbit Link but doesn’t see a PS5 there yet. Try again.'))
            self.cancel.wait(.3)
        with self.lock:
            self.state['message'] = tr('Connecting to your PS5 through Orbit Link…')
        self._link_reach(key)
        # The console's home address is not known yet: the PS5 reports it once trusted.
        self.helper = self.helper_factory(LINK_PLACEHOLDER, '')
        self.helper.via = ('127.0.0.1', HELPER_PORT)
        self.status = self.preview = None
        self.games = None
        self.route = 'away'
        for attempt in range(6):
            try:
                self.check_helper_version()
                break
            except FlowError as error:
                if error.code != 'unreachable' or attempt == 5:
                    raise
                self.cancel.wait(.5)
        self.helper.unlock(trust.strip())
        console = self.helper.link('GET')
        device = console.get('device') if isinstance(console.get('device'), dict) else {}
        if device.get('key') != key:
            raise FlowError('protocol', tr('The helper answering through Orbit Link is not this network’s PS5.'))
        host = next((address.rsplit(':', 1)[0] for address in console.get('candidates') or []
                     if isinstance(address, str) and self._private_address(address.rsplit(':', 1)[0])), None)
        if not host:
            raise FlowError('protocol', tr('The PS5 didn’t report its home network address.'))
        self.helper.host = host
        away_key = self.helper.link('POST', 'key').get('key')
        if not isinstance(away_key, str) or not re.fullmatch(r'[0-9a-f]{64}', away_key):
            raise FlowError('protocol', tr('The helper returned an invalid key for play away from home.'))
        # A key for home as well, while the trust code allows it: back home, no code is asked for.
        home_key = self._home_key()
        self._select(host)
        self.saved['link'] = {'host': host, 'key': key, 'token': away_key}
        if home_key:
            self.saved['token'] = home_key
        self._save()
        with self.lock:
            self.state.update(host=host, message='')
        self.refresh()

    @staticmethod
    def _private_address(text):
        try:
            lan_address(text)
            return True
        except FlowError:
            return False

    def link_setup(self, values):
        """At home: put the PS5 and this computer in one Orbit Link network."""
        if not self.helper or not self.status:
            raise FlowError('state', tr('Find and trust the console first.'))
        if self.route != 'home':
            raise FlowError('link_home', tr('Set up play away from home while this computer is on the same network as the PS5.'))
        self.check_helper_version()
        if not self.link_available:
            raise FlowError('route', tr('This PS5 helper does not include play away from home. Update the helper on your PS5.'))
        server = values.get('server', '')
        if not isinstance(server, str) or len(server) > 159:
            raise FlowError('link_field', tr('Check the Orbit Link server address.'))
        server = server.strip()
        # A server that lets only invited devices in gives a code from its dashboard.
        code = values.get('code', '')
        if not isinstance(code, str) or (code.strip() and not re.fullmatch(r'[A-Za-z0-9-]{4,31}', code.strip())):
            raise FlowError('link_field', tr('Enter the code from your Orbit Link server as shown, such as ABCD-EFGH.'))
        code = code.strip()
        if server and not re.fullmatch(r'https?://[A-Za-z0-9.:\[\]-]+(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?', server):
            raise FlowError('link_field', tr('Enter the server as https://, followed by its name.'))
        with self.lock:
            self.state['message'] = tr('Setting up play away from home on your PS5…')
        console = self.helper.link('GET')
        if console.get('configured') is not True:
            self.helper.link('POST', 'setup', server=server, network='Home', code=code)
            console = self.helper.link('GET')
        device = console.get('device') if isinstance(console.get('device'), dict) else {}
        key, network_server = device.get('key'), device.get('server')
        if not isinstance(key, str) or not LINK_KEY.fullmatch(key) or not isinstance(network_server, str) or len(network_server) > 200:
            raise FlowError('protocol', tr('The helper returned an invalid Orbit Link setup.'))
        self.check_cancel()
        with self.lock:
            self.state['message'] = tr('Adding this computer…')
        self._link_running()
        status = self.link_node.status()
        if status.get('configured') and not link.peer(status, key):
            # This computer belongs to another network: move it to the PS5's.
            self.link_node.act('leave', {})
            status = self.link_node.status()
        if not status.get('configured'):
            invite = self.helper.link('POST', 'invite')
            code = invite.get('code')
            if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9-]{4,32}', code):
                raise FlowError('protocol', tr('The helper returned an invalid Orbit Link code.'))
            if not self.link_node.act('setup', {'server': network_server, 'code': code}):
                raise FlowError('link_join', tr('This computer could not join the PS5’s Orbit Link network. Check its internet connection.'))
        deadline = time.monotonic() + 10
        while not link.peer(self.link_node.status(), key):
            self.check_cancel()
            if time.monotonic() >= deadline:
                raise FlowError('link_join', tr('This computer joined Orbit Link but does not see the PS5 yet. Try again.'))
            self.cancel.wait(.3)
        self._link_forwards(key)
        # Away from home the trust code can't be read; this key opens the helper through Orbit Link only.
        away_key = self.helper.link('POST', 'key').get('key')
        if not isinstance(away_key, str) or not re.fullmatch(r'[0-9a-f]{64}', away_key):
            raise FlowError('protocol', tr('The helper returned an invalid key for play away from home.'))
        self.saved['link'] = {'host': self.helper.host, 'key': key, 'token': away_key}
        self._save()
        with self.lock:
            self.state['message'] = (tr('Play away from home is on. Away from home, keep the PS5 on with the helper running, '
                                     'then choose Start playing.'))

    def link_off(self, values):
        """This computer leaves Orbit Link; at home the PS5 leaves too."""
        console_left = False
        if self.helper and self.route == 'home' and self.link_available:
            try:
                self.helper.link('POST', 'leave')
                console_left = True
            except FlowError:
                pass
        self._link_leave()
        self.saved.pop('link', None)
        self._save()
        with self.lock:
            self.state['message'] = (tr('Play away from home is off.') if console_left or self.route != 'away' else
                                     tr('Play away from home is off on this computer. At home, turn it off again to remove it from the PS5.'))
        if self.route == 'away':
            self.change({})

    def _link_leave(self, saved=False):
        try:
            if saved or self.saved_link() or self.link_node.running():
                self.link_node.start()
                self.link_node.act('leave', {})
        except FlowError:
            self.record('link_leave', 'failed')
        self.link_node.stop()

    def loader_ports(self):
        saved = self.saved.get('loader') if isinstance(self.saved.get('loader'), dict) else {}
        ports = {}
        for key, default in (('manager_port', loader.MANAGER_PORT), ('loader_port', loader.LOADER_PORT)):
            try:
                ports[key] = loader.port_number(saved.get(key), default)
            except FlowError:
                ports[key] = default
        return ports

    def launch(self, values):
        """Send the included helper to the PS5's loader, wait for it, then find it."""
        host = lan_address(values.get('host', ''))
        ports = self.loader_ports()
        manager_port = loader.port_number(values.get('manager_port'), ports['manager_port'])
        loader_port = loader.port_number(values.get('loader_port'), ports['loader_port'])
        token = self._saved_token(host)
        probe = self.helper_factory(host, token)
        self.helper = probe
        self.status = self.preview = None
        self.protocol = 0
        self.helper_version = self.firmware = self.live_repair = None
        self.games = None
        self.setup_available = False
        with self.lock:
            self.state.update(stage='find', host=host, user=None, preparation=None)
        try:
            probe.request('GET', '/v1/health')
        except FlowError as error:
            if error.code != 'unreachable':
                raise
        else:
            # A helper already answers: use it, or report that it is a different version.
            self.find({'host': host})
            return
        data = loader.bundled_helper()
        with self.lock:
            self.state.update(stage='find', host=host, user=None, preparation=None,
                              message=tr('Sending the Orbit Play helper to your PS5…'))
        launch_error = None
        try:
            method = loader.start_helper(host, data, manager_port, loader_port)
        except FlowError as error:
            if error.code != 'launch_unconfirmed':
                raise
            # A lost acknowledgement must not trigger another upload or launch.
            launch_error = error
            method = 'unconfirmed'
        self.record('launch', method)
        with self.lock:
            self.state['message'] = tr('Waiting for the helper to start…')
        deadline = time.monotonic() + 20
        while True:
            self.check_cancel()
            try:
                probe.request('GET', '/v1/health')
                break
            except FlowError as error:
                if error.code != 'unreachable':
                    raise
                if time.monotonic() >= deadline:
                    if launch_error is not None:
                        raise launch_error from None
                    raise FlowError('launch_timeout', tr('The helper was sent but has not answered yet. Check the PS5 '
                                    'for a message, then choose Find console.')) from None
            self.cancel.wait(.5)
        self.saved['loader'] = {'manager_port': manager_port, 'loader_port': loader_port}
        self._save()
        self.find({'host': host})

    def replace(self, values):
        """Stop the helper running on the PS5, then send and start the one included with this app."""
        host = lan_address(values.get('host', ''))
        ports = self.loader_ports()
        manager_port = loader.port_number(values.get('manager_port'), ports['manager_port'])
        token = self._saved_token(host)
        probe = self.helper_factory(host, token)
        with self.lock:
            self.state.update(stage='find', host=host, user=None, preparation=None,
                              message=tr('Stopping the helper on your PS5…'))
        try:
            health = probe.request('GET', '/v1/health')
        except FlowError as error:
            if error.code != 'unreachable':
                raise
            health = None  # nothing to stop
        if health is not None:
            stopped = False
            if token:
                # Helpers since 0.6.0 stop themselves for a computer they trust.
                try:
                    probe.request('POST', '/v1/quit')
                    stopped = True
                except FlowError as error:
                    if error.code == 'streaming':
                        raise FlowError('streaming', tr('Someone is streaming from this PS5 or pairing with it. Stop '
                                        'that first, or wait a minute, then choose Replace helper on PS5 again.')) from None
                    if error.code not in ('route', 'locked', 'helper'):
                        raise
            if not stopped:
                # An older helper, or one this computer isn't trusted by: Payload Manager stops it.
                pid = health.get('pid')
                manager = loader.PayloadManager(host, manager_port)
                try:
                    manager.probe()
                except loader.Unavailable:
                    raise FlowError('replace_manual', tr('Payload Manager is not answering, so Orbit Play can\'t stop '
                                    'the running helper. {how}', how=tr(loader.STOP_BY_HAND))) from None
                if type(pid) is not int or pid <= 1:
                    raise FlowError('replace_manual', tr('The running helper did not say which process it is. {how}',
                                                         how=tr(loader.STOP_BY_HAND)))
                manager.stop(pid)
            self.record('replace', 'quit' if stopped else 'payload-manager')
            deadline = time.monotonic() + 10
            while True:
                self.check_cancel()
                try:
                    probe.request('GET', '/v1/health')
                except FlowError as error:
                    if error.code == 'unreachable':
                        break
                    raise
                if time.monotonic() >= deadline:
                    raise FlowError('replace_manual', tr('The old helper is still running. {how}', how=tr(loader.STOP_BY_HAND)))
                self.cancel.wait(.5)
        self.launch({'host': host, 'manager_port': manager_port, 'loader_port': values.get('loader_port')})

    def check_helper_version(self):
        if not self.helper:
            raise FlowError('state', tr('Find the console first.'))
        self.protocol = 0
        self.helper_version = None
        self.setup_available = False
        health = self.helper.request('GET', '/v1/health')
        if health.get('app') != 'orbit-play' or type(health.get('protocol')) is not int or health['protocol'] != 3:
            raise FlowError('protocol', tr('This is not a compatible Orbit Play helper.'))
        self.protocol = health['protocol']
        self.setup_available = health.get('setup_available') is True
        self.link_available = health.get('link') is True
        version = health.get('version')
        # Only a bounded product version can reach UI state or diagnostics.
        if isinstance(version, str) and len(version) <= 48 and re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-(?:alpha|beta|rc)\.[0-9]+)?', version):
            self.helper_version = version
        if self.helper_version != __version__:
            self.status = self.preview = None
            with self.lock:
                self.state.update(stage='find', user=None, preparation=None)
            raise FlowError('version_mismatch',
                            tr('App {version}; running PS5 helper {value1}. Choose Replace helper on PS5 to stop it and start the {version_} helper.', version=__version__, value1=self.helper_version or "unknown", version_=__version__))

    def trust(self, values):
        self.check_helper_version()
        self.helper.unlock(values.get('code', ''))
        remembered = self._remember_trust()
        self.refresh()
        if not remembered:
            with self.lock:
                self.state['message'] = (tr('This PS5 could not save this computer, so it will ask for its code again '
                                         'after its helper restarts.'))

    def refresh(self):
        self.check_helper_version()
        status = self.helper.request('GET', '/v1/status')
        signature = identity(status)
        # Only a helper that answered as trusted becomes the selected PS5: a mistyped address or
        # one that is switched off never replaces it.
        self._select(self.helper.host)
        registrations = self.saved.get('registrations', {})
        key = self.helper.host + ':' + signature
        registration = registrations.get(key)
        # Away from home the helper takes this computer's away key; keep the home trust for home.
        token = self.saved.get('token', '') if self.route == 'away' else self.helper.token
        self.saved.update(host=self.helper.host, token=token, identity=signature,
                          registration=registration, registrations=registrations)
        self._save()
        self.status = status
        firmware = status.get('firmware')
        self.firmware = firmware if isinstance(firmware, str) and re.fullmatch(r'[0-9]{1,2}\.[0-9]{2}', firmware) else None
        if registration:
            registration['host'] = self.helper.host
        with self.lock:
            self.state.update(user=str(status.get('user', 'Local user'))[:64],
                              stage='ready' if registration else 'pair', message='', error=None)
        if self.games is None:
            self._load_games()
        if status.get('preparation_pending') is True:
            raise FlowError('recovery_required', tr('Restore the saved account settings before trying setup again. Your account ID will stay the same.'))
        if (not status.get('activated') or status.get('remote_play_enabled') is False) and not self.setup_available:
            raise FlowError('setup_unavailable', tr('This PS5 helper does not offer account setup. No setup changes were made.'))
        if not status.get('activated'):
            raise FlowError('activation_required', tr('Set up Remote Play for this PS5 profile before pairing.'))
        if status.get('remote_play_enabled') is False:
            raise FlowError('remote_play_disabled', tr('Enable Remote Play for this profile using its existing account ID.'))
        return signature

    def settings(self, values):
        # Playback and Controls each save their own fields; keep the others.
        preferences = validate(self.preferences | values)
        self.saved['settings'] = preferences
        self._save()
        with self.lock:
            self.preferences = preferences
            self.state['message'] = tr('Saved for your next stream.')

    def review(self, values):
        self.check_helper_version()
        if self.protocol < 2 or not self.helper:
            raise FlowError('protocol', tr('Run the updated PS5 helper to set up Remote Play.'))
        kind = values.get('kind', 'prepare')
        if kind not in ('prepare', 'restore'):
            raise FlowError('action', tr('Invalid preparation action.'))
        if kind == 'prepare' and not self.setup_available:
            raise FlowError('setup_unavailable', tr('This PS5 helper does not offer account setup. No setup changes were made.'))
        status = self.helper.request('GET', '/v1/status')
        result = self.helper.request('GET', '/v1/' + kind)
        proof = result.get('proof', '')
        if (identity(result) != identity(status) or not isinstance(proof, str) or len(proof) != 64
                or any(c not in '0123456789abcdef' for c in proof)):
            raise FlowError('protocol', tr('The setup review is invalid. Find the console again.'))
        self.preview = {'kind': kind, 'proof': proof, 'identity': identity(status)}
        with self.lock:
            self.state.update(user=str(status.get('user', 'Local user'))[:64], preparation={
                'kind': kind, 'new_identity': result.get('new_identity') is True,
                'recovering': result.get('recovering') is True})

    def prepare(self, values):
        self._apply_preparation('prepare', values)

    def restore(self, values):
        self._apply_preparation('restore', values)

    def _apply_preparation(self, kind, values):
        preview, self.preview = self.preview, None
        with self.lock:
            self.state['preparation'] = None
        if not preview or preview['kind'] != kind or values.get('confirmed') is not True:
            raise FlowError('review_required', tr('Review the selected user and confirm before making changes.'))
        self.check_helper_version()
        if self.protocol < 2:
            raise FlowError('protocol', tr('Run the updated PS5 helper to set up Remote Play.'))
        if kind == 'prepare' and not self.setup_available:
            raise FlowError('setup_unavailable', tr('This PS5 helper does not offer account setup. No setup changes were made.'))
        if identity(self.helper.request('GET', '/v1/status')) != preview['identity']:
            raise FlowError('user_changed', tr('The PS5 profile changed. Review setup again.'))
        self.helper.request('POST', '/v1/' + kind, proof=preview['proof'])
        try:
            self.refresh()
        except FlowError as error:
            if kind != 'restore' or error.code not in ('activation_required', 'remote_play_disabled'):
                raise
            self.error(error)
        with self.lock:
            self.state['error'] = None
            self.state['message'] = ((tr('Local setup saved. Choose Pair locally.') if self.firmware in TESTED_FIRMWARE else
                                      tr('Local setup saved. Restart your PS5, run the helper again, then pair.'))
                                     if kind == 'prepare' else tr('Backup restored. Restart your PS5 and run the helper again. Any assigned account ID was retained to protect newer saves.'))

    def _register(self, payload):
        process = subprocess.Popen(engine_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, cwd=ROOT)
        deadline = time.monotonic() + 35
        try:
            data = json.dumps(payload)
            while True:
                self.check_cancel()
                try:
                    output, errors = process.communicate(data, timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    data = None
                    if time.monotonic() >= deadline:
                        raise FlowError('pair_timeout', tr('Registration timed out. Keep the same user logged in, then try again.')) from None
            if process.returncode:
                # Only fixed worker markers leave this method; never log native output.
                if 'ORBIT_PLAY_REGISTRATION_FAILED' in errors.splitlines():
                    http_status = application_reason = None
                    for line in errors.splitlines():
                        status = re.fullmatch(r'ORBIT_PLAY_REGISTRATION_HTTP:([1-5][0-9]{2})', line)
                        reason = re.fullmatch(r'ORBIT_PLAY_REGISTRATION_REASON:([0-9a-f]{8})', line)
                        if status:
                            http_status = int(status[1])
                            self.record('engine_pair_http', 'rejected', int(status[1]))
                        if reason:
                            application_reason = int(reason[1], 16)
                            self.record('engine_pair_reason', 'rejected', application_reason)
                    self.record('engine_pair', 'registration_failed')
                    if http_status == 403:
                        raise FlowError('pair_rejected', tr('The PS5 rejected pairing. {hint}', hint=self._rejection_hint(application_reason)))
                    raise FlowError('pair_failed', tr('Pairing did not finish. Keep the selected PS5 profile logged in and try again.'))
                self.record('engine_pair', 'worker_failed', process.returncode)
                raise FlowError('engine', tr('The pairing engine on this computer could not finish. Export diagnostics from Console setup → Profile & connection options.'))
            return output
        finally:
            self._terminate(process)
            process.stdin.close()
            process.stdout.close()
            process.stderr.close()

    def _capture_pair_failure(self, error):
        # ConfirmDeviceRegist runs once per second. Read its result before cancel
        # clears the console's registration attempt, including a fast rejection.
        deadline = time.monotonic() + 1.2
        while self.protocol >= 2 and not self.cancel.is_set():
            try:
                diagnostic = self.helper.request('GET', '/v1/diagnostics')
            except Exception:
                return
            native = diagnostic.get('native_code')
            if type(native) is int and -0x80000000 <= native <= 0x7fffffff and native:
                error.native = native
                self.record('helper_pair', 'failed', native)
                return
            if diagnostic.get('pair_state') != 2 or time.monotonic() >= deadline:
                return
            self.cancel.wait(.1)

    def pair(self, values):
        if not self.helper or not self.status:
            raise FlowError('state', tr('Find and trust the console first.'))
        before = identity(self.status)
        if self.refresh() != before:
            raise FlowError('user_changed', tr('The active PS5 user changed. Check the user shown, then pair again.'))
        with self.lock:
            self.state['stage'] = 'pairing'
        started = False
        try:
            self.check_cancel()
            proof = self._session_review(before)
            self._note_live_repair('pair', self.helper.request('POST', '/v1/pair', proof=proof))
            started = True
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                self.check_cancel()
                pair = self.helper.request('GET', '/v1/pair')
                if pair.get('state') == 'ready':
                    break
                if pair.get('state') != 'preparing':
                    raise FlowError('expired', tr('The console pairing request ended before registration. Start a new pairing request.'))
                self.cancel.wait(.25)
            else:
                raise FlowError('native_timeout', tr('The PS5 pairing API did not respond. Restart the helper before retrying.'))
            if identity(pair) != before:
                raise FlowError('user_changed', tr('The active PS5 user changed during pairing. Find the console again.'))
            pin = pair.get('pin', '')
            if not isinstance(pin, str) or len(pin) != 8 or not pin.isascii() or not pin.isdigit():
                raise FlowError('protocol', tr('The helper returned an invalid pairing response.'))
            # Away from home, Orbit Link forwards the PS5's Remote Play ports to this computer.
            target = '127.0.0.1' if self.route == 'away' else self.helper.host
            output = self._register({'action': 'register', 'host': target, 'pin': pin, 'account_id': pair['account_id']})
            try:
                registration = json.loads(output)
                if (not registration.get('regist_key') or len(bytes.fromhex(registration['morning'])) != 16
                        or registration['host'] != target or registration['target'] != 'PS5_1'):
                    raise ValueError()
                registration['host'] = self.helper.host
            except (ValueError, KeyError, TypeError, AttributeError):
                raise FlowError('engine', tr('The streaming engine returned an invalid registration.')) from None
            self.check_cancel()
            if identity(self.helper.request('GET', '/v1/status')) != before:
                raise FlowError('user_changed', tr('The active user changed. Pair again with the intended user.'))
            self.saved['registration'] = registration
            self.saved['registrations'][self.helper.host + ':' + before] = registration
            self._save()
            with self.lock:
                self.state.update(stage='ready', message=tr('Paired through Orbit Link. Your PS5 is ready.') if self.route == 'away'
                                  else tr('Paired locally. Your PS5 is ready.'))
        except FlowError as error:
            if started and error.code in ('pair_failed', 'pair_rejected', 'pair_timeout', 'native_error'):
                self._capture_pair_failure(error)
            raise
        finally:
            if started and self.protocol >= 2:
                try:
                    self.helper.request('POST', '/v1/cancel')
                except FlowError:
                    pass

    def _note_live_repair(self, operation, result):
        # The helper repairs the whole live connection only on the verified 13.60 layout; on
        # other firmware it turns on the profile's Remote Play permission alone, when it can.
        repaired = result.get('live_repair')
        if type(repaired) is bool:
            self.live_repair = repaired
            partly = repaired and result.get('live_mode') == 'permission'
            self.record('helper_live_' + operation, 'permission' if partly else 'repaired' if repaired else 'skipped')

    def _rejection_hint(self, application_reason=None):
        if application_reason == 0x80108b03:
            # The console refuses registration until the selected profile has
            # Remote Play turned on; on untested firmware the helper cannot set
            # this for the profile, so the user does it on the PS5.
            return tr('Under Settings → System → Remote Play, turn on Enable Remote Play, then pair.')
        if self.firmware not in TESTED_FIRMWARE or self.live_repair is False:
            return tr('Orbit Play could not prepare the live connection for this profile. Restart the PS5, run the '
                      'helper again and retry. Export diagnostics from Console setup → Profile & connection options if it still fails.')
        return tr('Check Remote Play availability for this profile. Export diagnostics from Console setup → Profile & connection options before retrying.')

    def _session_review(self, expected):
        # Wait for any previous session lease or temporary pairing worker state to clear.
        deadline = time.monotonic() + 20
        while True:
            self.check_cancel()
            try:
                review = self.helper.request('GET', '/v1/session')
                break
            except FlowError as error:
                if error.code not in ('busy', 'link_busy') or time.monotonic() >= deadline:
                    raise
                self.cancel.wait(.25)
        proof = review.get('proof')
        if identity(review) != expected:
            raise FlowError('user_changed', tr('The PS5 profile changed. Check the user shown before continuing.'))
        if not isinstance(proof, str) or not re.fullmatch(r'[0-9a-f]{64}', proof):
            raise FlowError('protocol', tr('The helper returned an invalid connection review.'))
        return proof

    def _clear_saved_session_proof(self):
        if 'active_session_proof' in self.saved or 'active_session_host' in self.saved:
            self.saved.pop('active_session_proof', None)
            self.saved.pop('active_session_host', None)
            self._save()

    def _open_session(self, expected):
        stale = self.session_proof or (
            self.saved.get('active_session_proof')
            if self.helper and self.saved.get('active_session_host') == self.helper.host else None
        )
        if stale:
            # A lease whose release failed with the connection or an earlier abrupt exit: end it first,
            # or the helper refuses this review as busy until the lease expires.
            self.session_proof = stale
            self._release_session()
            if self.session_proof:
                self.session_proof = None
                self._clear_saved_session_proof()
        proof = self._session_review(expected)
        retried_review = False
        result = None
        while result is None:
            # Retain proof before POST: if its reply is lost, finally can still
            # release the changes that the helper may already have applied.
            self.session_proof = proof
            if self.helper:
                self.saved['active_session_proof'] = proof
                self.saved['active_session_host'] = self.helper.host
                self._save()
            deadline = time.monotonic() + 20
            while True:
                self.check_cancel()
                try:
                    result = self.helper.request('POST', '/v1/session', proof=proof)
                    break
                except FlowError as error:
                    if error.code in ('busy', 'link_busy') and time.monotonic() < deadline:
                        self.cancel.wait(.25)
                        continue
                    if error.code in ('review_required', 'session_expired') and not retried_review:
                        retried_review = True
                        proof = self._session_review(expected)
                        break
                    raise
        if result.get('state') != 'active':
            raise FlowError('protocol', tr('The helper did not confirm the live connection.'))
        self._note_live_repair('session', result)
        self.session_renew_at = time.monotonic() + 10

    def _renew_session(self):
        if self.session_proof and time.monotonic() >= self.session_renew_at:
            result = self.helper.request('POST', '/v1/session', proof=self.session_proof)
            if result.get('state') != 'active':
                raise FlowError('session_expired', tr('The PS5 connection ended. Find the console again.'))
            self.session_renew_at = time.monotonic() + 10

    def _close_session(self):
        proof = self.session_proof or (
            self.saved.get('active_session_proof')
            if self.helper and self.saved.get('active_session_host') == self.helper.host else None
        )
        if proof:
            try:
                self.helper.request('POST', '/v1/session/end', proof=proof)
            except FlowError as error:
                if error.code not in ('session_expired', 'review_required'):
                    raise
            self.session_proof = None
            self._clear_saved_session_proof()

    def _release_session(self):
        """Release the lease without masking the error that ended the stream.

        If the helper is unreachable, the proof is kept for the next attempt and the
        helper ends the unrenewed lease itself (SF_LIVE_TTL)."""
        try:
            self._close_session()
        except FlowError:
            pass

    @staticmethod
    def _terminate(process):
        if process and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def _stream(self):
        self.check_cancel()
        process = subprocess.Popen(engine_command(), cwd=ROOT, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        with self.lock:
            self.player = process
        markers = queue.Queue()
        def read_output():
            for line in process.stdout:
                line = line.strip()
                if line == 'ORBIT_PLAY_CONNECTED':
                    markers.put(('connected', 0))
                elif line in ('ORBIT_PLAY_LOGIN_PIN:0', 'ORBIT_PLAY_LOGIN_PIN:1'):
                    markers.put(('passcode', line.endswith('1')))
                elif re.fullmatch(r'ORBIT_PLAY_STREAM_REASON:[0-9a-f]{8}', line):
                    markers.put(('application_reason', int(line.split(':')[1], 16)))
                elif line.startswith('ORBIT_PLAY_QUIT:'):
                    try:
                        reason = int(line.split(':')[1])
                        if 0 <= reason <= 13:
                            markers.put(('quit', reason))
                    except ValueError:
                        pass
            markers.put(('end', 0))
        reader = threading.Thread(target=read_output, daemon=True)
        try:
            # The worker reads one request line; stdin stays open for a login passcode.
            registration = self.saved['registration']
            if self.route == 'away':
                # Orbit Link forwards the PS5's Remote Play ports to this computer.
                registration = dict(registration, host='127.0.0.1')
            # The player keeps its control socket in this copy's own folder (see --state-dir).
            process.stdin.write(json.dumps({'action': 'stream', 'registration': registration, 'settings': self.preferences,
                                            'state_dir': str(Path(self.store.path).resolve()),
                                            'language': i18n.language()}) + '\n')
            process.stdin.flush()
            reader.start()
            connected, reason, application_reason = False, None, None
            with self.lock:
                self.passcode_answered = False
            deadline = time.monotonic() + self.connect_timeout
            while True:
                self.check_cancel()
                self._renew_session()
                try:
                    event, value = markers.get(timeout=.2)
                except queue.Empty:
                    with self.lock:
                        if self.passcode_answered:
                            self.passcode_answered = False
                            deadline = time.monotonic() + self.connect_timeout
                        waiting = self.passcode_player is not None
                    # Typing a passcode has no time limit; Stop still works.
                    if not connected and not waiting and time.monotonic() >= deadline:
                        raise FlowError('connect_timeout', tr('The stream did not start. Check the PS5 user, login passcode and Remote Play settings.'))
                    continue
                if event == 'connected':
                    connected = True
                    self.stream_connected = True
                    with self.lock:
                        self.passcode_player = None
                        self.state.update(stage='playing', passcode_incorrect=False,
                                          message=tr('Your stream is open in the Orbit Play player.'))
                    if self.game_pending and self.session_proof:
                        # On its own thread: the player's output and the lease keep being served.
                        title, self.game_pending = self.game_pending, None
                        threading.Thread(target=self._start_game, args=(title, self.session_proof), daemon=True).start()
                elif event == 'passcode':
                    self._request_passcode(process, value)
                elif event == 'quit':
                    reason = value
                elif event == 'application_reason':
                    application_reason = value
                    self.record('engine_stream_reason', 'rejected', value)
                else:
                    process.wait(timeout=3)
                    if reason is not None:
                        self.record('stream', 'quit', reason)
                    if reason == 12:
                        raise FlowError('shutdown', tr('The PS5 ended the stream or entered rest mode. Wake it before playing again.'))
                    if connected and reason in (7, 8, 9, 10, 11):
                        raise FlowError('disconnected', tr('The stream disconnected. Check your local network, then try again.'))
                    if process.returncode or not connected:
                        message = {4: tr('Another Remote Play session is using the console.'),
                                   6: tr('The console and streaming engine versions are incompatible.'),
                                   3: tr('The PS5 declined the connection. Check the active profile. Export diagnostics from Console setup → Profile & connection options.')
                                   }.get(reason, tr('The player stopped. Check your controller, audio device and PS5, then retry.'))
                        if application_reason == 0x80108b12:
                            message = tr('The PS5 rejected the live Remote Play permission. {hint}', hint=self._rejection_hint())
                        raise FlowError('stream_failed', message)
                    return
        finally:
            self._terminate(process)
            if reader.ident:
                reader.join(timeout=3)
            process.stdout.close()
            if not process.stdin.closed:
                process.stdin.close()
            with self.lock:
                self.player = self.passcode_player = None

    def _request_passcode(self, process, incorrect):
        """The PS5 profile has a login passcode: reuse this run's, or ask for it."""
        key = self.saved.get('identity')
        self.record('stream_passcode', 'incorrect' if incorrect else 'requested')
        if incorrect:
            self.passcodes.pop(key, None)
        elif key in self.passcodes:
            self._send_passcode(process, self.passcodes[key])
            return
        with self.lock:
            self.passcode_player = process
            self.state.update(stage='passcode', passcode_incorrect=incorrect, message=(
                tr('That passcode wasn’t accepted. Enter the PS5 login passcode again.') if incorrect
                else tr('Enter the login passcode of this PS5 profile.')))

    @staticmethod
    def _send_passcode(process, code):
        try:
            process.stdin.write(f'LOGIN_PIN:{code}\n')
            process.stdin.flush()
        except (OSError, ValueError):
            pass  # The player already ended; its exit is reported as usual.

    def passcode(self, values):
        code = values.get('code')
        if not isinstance(code, str) or not re.fullmatch(r'[0-9]{4}', code):
            raise FlowError('passcode', tr('Enter the four-digit login passcode.'))
        with self.lock:
            process, self.passcode_player = self.passcode_player, None
            if process is None:
                raise FlowError('state', tr('The PS5 isn’t asking for a passcode.'))
            self.passcodes[self.saved.get('identity')] = code
            self.passcode_answered = True
            self.state.update(stage='connecting', passcode_incorrect=False, message=tr('Checking the passcode…'))
        self._send_passcode(process, code)

    def updates_enabled(self):
        settings = self.saved.get('updates')
        return not isinstance(settings, dict) or settings.get('enabled') is not False

    def update_available(self):
        settings = self.saved.get('updates') if isinstance(self.saved.get('updates'), dict) else {}
        latest = settings.get('latest')
        if not self.updates_enabled() or not updates.newer(latest):
            return None
        return {'version': latest}

    def check_updates(self):
        """Ask for the latest release when the last answer is a day old."""
        if not self.updates_enabled() or not self.updates_checking.acquire(blocking=False):
            return
        try:
            settings = dict(self.saved.get('updates') or {})
            checked, now = settings.get('checked'), self.clock()
            if type(checked) is int and 0 <= now - checked < updates.INTERVAL:
                return
            try:
                latest = self.latest_release()
            except Exception:
                # Offline or unexpected data: try again on the next hourly pass.
                self.record('update_check', 'failed')
                return
            self.record('update_check', 'newer' if updates.newer(latest) else 'current')
            with self.lock:
                if self.updates_enabled():
                    self.saved['updates'] = {'enabled': True, 'checked': int(now), 'latest': latest}
                    self._save()
        finally:
            self.updates_checking.release()

    def watch_updates(self):
        while not self.updates_stop.is_set():
            try:
                self.check_updates()
            except Exception:
                self.record('update_check', 'internal')  # try again on the next pass
            self.updates_stop.wait(3600)

    def update_check(self, values):
        enabled = values.get('enabled')
        if type(enabled) is not bool:
            raise FlowError('settings', tr('Invalid update setting.'))
        with self.lock:
            self.saved['updates'] = dict(self.saved.get('updates') or {}, enabled=enabled)
            self._save()
            self.state['message'] = (tr('Orbit Play checks for updates once a day.') if enabled
                                     else tr('Update checks are off.'))
        if enabled:
            threading.Thread(target=self.check_updates, daemon=True).start()

    def update_app(self, values):
        """Download the newer release, check it against the release's own list, install it over this
        copy and restart into it."""
        notice = self.update_available()
        if not notice:
            raise FlowError('state', tr('No newer version is available.'))
        tag = updater.package_tag()
        if self.update_target is None or tag is None or self.quit_app is None:
            raise FlowError('update_unavailable', tr(updater.NOT_HERE))
        version, target = notice['version'], self.update_target
        name = updater.package_name(version, tag)
        folder = self.store.path / 'updates'
        self.updating = True
        try:
            with self.lock:
                self.state['message'] = tr('Checking Orbit Play {version}…', version=version)
            size, sha256 = updater.release_entry(version, name)
            def progress(done, total):
                with self.lock:
                    self.state['message'] = tr('Downloading Orbit Play {version}… {value1}%', version=version, value1=done * 100 // total)
            package = updater.download(version, name, size, sha256, folder, progress, self.cancel.is_set)
            with self.lock:
                self.state['message'] = tr('Installing Orbit Play {version}…', version=version)
            try:
                if sys.platform == 'darwin':
                    staged = updater.stage_macos(package, target, version)
                elif sys.platform == 'win32':
                    staged = updater.stage_windows(package, target)
                else:
                    staged = updater.stage_linux(package, target)
            finally:
                package.unlink(missing_ok=True)
            self.record('update_app', 'installed')
            with self.lock:
                self.state['message'] = tr('Restarting into Orbit Play {version}…', version=version)
            updater.finish(staged, target, folder, version=version)
        finally:
            self.updating = False
        self.quit_app()

    def open_update(self, values):
        notice = self.update_available()
        if not notice:
            raise FlowError('state', tr('No newer version is available.'))
        self.open_url(updates.release_page(notice['version']))

    # The interface language.

    def follow_system(self, tags=None):
        """The computer's own languages, used while no language is chosen in the app."""
        self.system_language = i18n.system_language(tags)
        if self.saved.get('language') not in i18n.CODES:
            i18n.set_language(self.system_language)

    def language(self, values):
        """Choose the interface language; no code follows the computer's own again."""
        code = values.get('code', '')
        if code != '' and code not in i18n.CODES:
            raise FlowError('language', tr('Choose a language from the list.'))
        if code:
            self.saved['language'] = code
        else:
            self.saved.pop('language', None)
        self._save()
        i18n.set_language(code or self.system_language or 'en')
        with self.lock:
            self.state['message'] = ''

    def languages(self):
        """What the interface needs to show itself in the language in use, and to offer the others."""
        choice = self.saved.get('language')
        return {'language': i18n.language(), 'choice': choice if choice in i18n.CODES else '',
                'right_to_left': i18n.right_to_left(), 'languages': [list(entry) for entry in i18n.LANGUAGES],
                'catalogue': i18n.catalogue(i18n.language())}

    # The controller check on the Controls screen: outside a stream, which reads the controller itself.

    def _streaming(self):
        with self.lock:
            return self.busy and self.state['stage'] in ('connecting', 'passcode', 'playing', 'reconnecting')

    def controller_open(self, values):
        if not self._streaming():
            self.probe.start()

    def controller_close(self, values):
        self.probe.stop()

    def controller_rumble(self, values):
        self.probe.rumble()

    def controller_state(self):
        """What the Controls screen shows of the controller: the check's latest reading."""
        if self._streaming():
            return {'connected': False, 'running': False, 'streaming': True}
        return self.probe.read()

    # Start a game from the app, and turn the PS5 off when done.

    def _load_games(self):
        """The games installed on the connected PS5, to choose where its streams start. Asked
        for once per connection; a PS5 that gives no list just has nothing to choose from."""
        games, seen = [], set()
        try:
            listed = self.helper.request('GET', '/v1/games', limit=400000).get('games')
        except FlowError as error:
            self.record('games', 'failed', code=error.code)
            listed = None
        for game in listed if isinstance(listed, list) else ():
            title = game.get('id') if isinstance(game, dict) else None
            if not isinstance(title, str) or not TITLE.fullmatch(title) or title in seen or len(games) == GAMES:
                continue
            seen.add(title)
            games.append({'id': title, 'name': console_name(game.get('name'), GAME_NAME) or title,
                          'platform': game.get('platform') if game.get('platform') in ('ps5', 'ps4') else ''})
        games.sort(key=lambda game: (game['name'].casefold(), game['id']))
        with self.lock:
            self.games = games

    def _chosen_game(self):
        """The title a stream from the selected PS5 starts in, or '' for its home screen."""
        title = self.saved.get('game')
        return title if isinstance(title, str) and TITLE.fullmatch(title) else ''

    def game(self, values):
        """Choose the game streams from the connected PS5 start in; no ID is its home screen."""
        if not self.helper or not self.status or self.saved.get('host') != self.helper.host:
            raise FlowError('state', tr('Find and trust the console first.'))
        title = values.get('id', '')
        if title == '':
            self.saved.pop('game', None)
        elif isinstance(title, str) and TITLE.fullmatch(title) and any(game['id'] == title for game in self.games or []):
            self.saved['game'] = title
        else:
            raise FlowError('game', tr('That game is not installed on this PS5.'))
        self._save()

    def _start_game(self, title, proof):
        """Once a play's stream is open: ask the PS5 to start the chosen game. The stream goes
        on whatever the answer."""
        try:
            self.helper.request('POST', f'/v1/games/{title}/launch', proof=proof)
            self.record('game', 'started')
        except FlowError as error:
            self.record('game', 'failed', code=error.code)
            with self.lock:
                if self.state['stage'] == 'playing':
                    self.state['message'] = (tr('Your stream is open, but the PS5 could not start the chosen game. '
                                             'Start it from the PS5’s home screen.'))
        except Exception:
            self.record('game', 'internal')

    def _shortcut_console(self, wanted):
        """The saved PS5 a shortcut names by its name or address; the last one used when it names none."""
        wanted = console_name(wanted, 80)
        rows = self.consoles_snapshot()
        if not rows:
            raise FlowError('shortcut', tr('No PS5 is saved on this computer yet. Connect one in Console setup, then use the shortcut again.'))
        if not wanted:
            selected = [row['host'] for row in rows if row['selected']]
            return selected[0] if selected else rows[0]['host']
        named = [row['host'] for row in rows
                 if wanted == row['host'] or wanted.casefold() in {name.casefold() for name in (row['name'], row['console_name']) if name}]
        if len(named) == 1:
            return named[0]
        raise FlowError('shortcut', tr('More than one saved PS5 is called “{wanted}”. Use its address in the shortcut instead.', wanted=wanted) if named else
                        tr('No saved PS5 is called “{wanted}”. Use a name or address from Saved consoles in Console setup.', wanted=wanted))

    def shortcut(self, values):
        """A shortcut's whole play (--play): find the saved PS5, play, and close the app once the
        stream has ended. Anything that needs the user first stays on screen instead."""
        host = self._shortcut_console(values.get('console', ''))
        self.find({'host': host})
        with self.lock:
            ready = self.state['stage'] == 'ready'
        if not ready:
            raise FlowError('shortcut', tr('This PS5 is not paired on this computer yet. Pair it in Console setup, then use the shortcut again.'))
        title = values.get('game')
        if title:
            if not isinstance(title, str) or not any(game['id'] == title for game in self.games or []):
                raise FlowError('game', tr('The shortcut’s game is not installed on this PS5. Use a title ID such as PPSA01234 from a game the PS5 lists.'))
            self.game_once = title
        self.power_off_once = values.get('power_off') is True
        try:
            self.play({})
        finally:
            self.game_once, self.power_off_once = None, False
        if self.after_shortcut:
            self.after_shortcut()

    def _turn_off(self, stopped):
        """After a play that was chosen to end with the PS5 off: ask it to turn itself off."""
        try:
            self.helper.request('POST', '/v1/power/off')
        except FlowError as error:
            self.record('power_off', 'failed', code=error.code)
            with self.lock:
                self.state.update(stage='ready', message=(
                    tr('Stopped. The PS5 could not be turned off from here: turn it off with its controller.') if stopped else
                    tr('Stream ended. The PS5 could not be turned off from here: turn it off with its controller.')))
            return
        self.record('power_off', 'asked')
        self.change({})
        with self.lock:
            self.state['message'] = (tr('Stopped. Your PS5 is turning off.') if stopped else
                                     tr('Stream ended. Your PS5 is turning off.'))

    def play(self, values):
        if not self.saved.get('registration'):
            raise FlowError('state', tr('Pair this console first.'))
        self.probe.stop()  # the player reads the controller from here on
        if not self.helper:
            registration = self.saved.get('registration') or {}
            host = (values or {}).get('host') or registration.get('host') or self.saved.get('host')
            if not host:
                raise FlowError('state', tr('Pair this console first.'))
            self.find({'host': host})
            if not self.helper or not self.saved.get('registration'):
                raise FlowError('state', tr('Pair this console first.'))
        before = self.saved.get('identity')
        title, self.game_once = self.game_once or self._chosen_game(), None
        power_off, self.power_off_once = self.preferences['power_off'] or self.power_off_once, False
        # Only a game the PS5 still lists is started, once, when the stream first opens.
        self.game_pending = title if any(game['id'] == title for game in self.games or []) else None
        self.stream_connected = False
        try:
            for attempt in range(4):
                self.check_cancel()
                try:
                    if self.refresh() != before or not self.saved.get('registration'):
                        raise FlowError('user_changed', tr('The active user changed. Check the user shown before playing.'))
                    with self.lock:
                        self.state.update(stage='reconnecting' if attempt else 'connecting', passcode_incorrect=False,
                                          message=tr('Reconnecting ({attempt}/3)…', attempt=attempt) if attempt else '')
                    try:
                        self._open_session(before)
                        self._stream()
                    finally:
                        self._release_session()
                    break
                except FlowError as error:
                    retryable = error.code == 'disconnected' or (attempt > 0 and error.code == 'unreachable')
                    if not retryable or not self.preferences['reconnect'] or attempt == 3:
                        raise
                    self.record('play', 'retry', code=error.code)
                    with self.lock:
                        self.state.update(stage='reconnecting', message=tr('Connection lost. Retrying ({value0}/3)…', value0=attempt + 1))
                    self.cancel.wait(2 ** attempt)
        except FlowError as error:
            # Stop is one way of being done playing; a stream that never opened or failed is not.
            if error.code != 'cancelled' or not self.stream_connected or not power_off:
                raise
            self._turn_off(True)
            return
        if self.stream_connected and power_off:
            self._turn_off(False)
            return
        with self.lock:
            self.state.update(stage='ready', message=tr('Stream ended. Ready when you are.'))

    def autostart(self, values):
        """Auto-start: Payload Manager on the PS5 starting the helper by itself each time the
        jailbreak loads it, so nothing has to be sent after a PS5 restart."""
        on = values.get('enabled')
        if type(on) is not bool:
            raise FlowError('action', tr('Unknown action.'))
        with self.lock:
            finding = self.state['stage'] == 'find'
            shown = self.state.get('host', '')
        host = lan_address(values.get('host') or shown)
        manager_port = loader.port_number(values.get('manager_port'), self.loader_ports()['manager_port'])
        data = loader.bundled_helper() if on else None
        with self.lock:
            if finding:
                self.state['host'] = host
            self.state['message'] = tr('Asking Payload Manager on your PS5…')
        state = loader.PayloadManager(host, manager_port).set_autostart(on, data)
        states = self.saved.get('autostart')
        self.saved['autostart'] = dict(states if isinstance(states, dict) else {}, **{host: state})
        self.saved['loader'] = dict(self.loader_ports(), manager_port=manager_port)
        self._save()
        with self.lock:
            self.state['message'] = {
                'on': tr('Auto-start is on. Payload Manager starts the Orbit Play helper each time the jailbreak loads it.'),
                'listed': tr('The Orbit Play helper is on Payload Manager’s Autoload list, but Autoload is turned off '
                             'there. Turn Autoload on in Payload Manager on the PS5.'),
                'off': tr('Auto-start is off. After a PS5 restart, choose Start helper on PS5.')}[state]

    def _autostart_state(self):
        """What Payload Manager last told this app about auto-start on the PS5 shown."""
        states = self.saved.get('autostart')
        state = states.get(self.state.get('host')) if isinstance(states, dict) else None
        return state if state in ('on', 'listed', 'off') else None

    def forget(self, values):
        with self.lock:
            self.state['message'] = tr('Removing saved connections…')
        selected = self.saved.get('host')
        for host in ([selected] if isinstance(selected, str) and selected else []) + list(self._console_records()):
            self._forget_on_console(host, self._saved_token(host))
        self._link_leave(self._any_link() is not None)
        kept = {'language': self.saved['language']} if self.saved.get('language') in i18n.CODES else {}
        self.saved = {'settings': dict(self.preferences), 'updates': self.saved.get('updates'), **kept}
        self._save()
        self.change(values)
        with self.lock:
            self.state.update(host='', message=tr('Saved connections removed from this computer.'))

    def change(self, values):
        if getattr(self.helper, 'close', None):
            self.helper.close()
        self.helper = self.status = self.preview = None
        self.protocol = 0
        self.route = None
        self.link_available = False
        self.helper_version = self.firmware = self.live_repair = None
        self.games = None
        with self.lock:
            self.state = {'stage': 'find', 'host': self.saved.get('host', ''), 'message': ''}

    def close(self):
        self.cancel.set()
        self.updates_stop.set()
        self.probe.stop()
        with self.lock:
            player = self.player
        self._terminate(player)
        if getattr(self.helper, 'close', None):
            self.helper.close()
        self.link_node.stop()
