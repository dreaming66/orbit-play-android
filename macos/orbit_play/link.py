"""Play away from home through Orbit Link.

The PS5 side of Orbit Link runs inside the Orbit Play helper (its /v1/link
routes). The computer side is Orbit Link's node, bundled with Orbit Play: it
runs as its own process with its files in Orbit Play's state folder, answers
on a free loopback port and forwards the helper and Remote Play ports of the
PS5 to 127.0.0.1 on this computer.
"""
import http.client
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

from .helper import FlowError
from .i18n import tr
from .runtime import ROOT

# Orbit Play's own Orbit Link server; the PS5 helper offers the same one.
PUBLIC_SERVER = 'https://link.orbitplay.dev'
# The Remote Play preset of Orbit Link forwards these, plus the helper's port.
# Pairing first looks for the console with a UDP packet to 9295, then registers over TCP 9295.
REMOTE_PLAY = (('tcp', 9295), ('udp', 9295), ('udp', 9296), ('udp', 9297), ('udp', 9302), ('tcp', 34179))
NODE_NAME = 'orbit-link-node.exe' if sys.platform == 'win32' else 'orbit-link-node'


def node_path():
    """The bundled node, or a development build of ../native-link (or ../link)."""
    override = os.environ.get('ORBIT_PLAY_LINK_NODE')
    if override:
        return Path(override)
    if getattr(sys, 'frozen', False):
        return ROOT / 'link' / NODE_NAME
    native_link = ROOT.parent / 'native-link' / 'target' / 'release' / NODE_NAME
    if native_link.is_file():
        return native_link
    return ROOT.parent / 'link' / 'target' / 'release' / NODE_NAME


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


class Node:
    """One Orbit Link node process, owned by this Orbit Play."""

    def __init__(self, data_dir, path=None):
        self.data_dir = Path(data_dir)
        self.path = Path(path) if path else node_path()
        self.process = None
        self.port = None
        self.started = 0.0
        self.lock = threading.Lock()

    def running(self):
        return self.process is not None and self.process.poll() is None

    def start(self):
        with self.lock:
            if self.running():
                return
            if not self.path.is_file():
                raise FlowError('link_missing', tr('This Orbit Play build does not include Orbit Link.'))
            self.data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
            self.port = free_port()
            self.started = time.monotonic()
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if sys.platform == 'win32' else 0
            # The node stops by itself when this pipe closes, even if Orbit Play is killed.
            self.process = subprocess.Popen(
                [str(self.path), '--data', str(self.data_dir), '--listen', f'127.0.0.1:{self.port}',
                 '--no-browser', '--exit-with-stdin'],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        deadline = time.monotonic() + 10
        while True:
            try:
                self.call('status')
                return
            except FlowError:
                if not self.running() or time.monotonic() >= deadline:
                    self.stop()
                    raise FlowError('link_failed', tr('Orbit Link could not start on this computer.')) from None
                time.sleep(.1)

    def stop(self):
        with self.lock:
            process, self.process = self.process, None
        if process is None:
            return
        try:
            process.stdin.close()
            process.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()

    def call(self, action, fields=None, timeout=20):
        """GET the status, or POST an action with its fields (the node's JSON API)."""
        if not self.port:
            raise FlowError('link_failed', tr('Orbit Link is not running on this computer.'))
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        try:
            if fields is None:
                connection.request('GET', '/api/status')
            else:
                connection.request('POST', '/api/' + action, body=json.dumps(fields),
                                   headers={'Content-Type': 'application/json'})
            response = connection.getresponse()
            data = json.loads(response.read(1 << 20))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            raise FlowError('link_failed', tr('Orbit Link on this computer did not answer.')) from None
        finally:
            connection.close()

    def status(self):
        return self.call('status')

    def act(self, action, fields):
        """Runs an action; returns its answer, or None when Orbit Link refused it."""
        result = self.call(action, fields)
        return result if result.get('ok') is True else None


def peer(status, key):
    """The PS5 in this node's status, or None."""
    for entry in status.get('peers') or []:
        if isinstance(entry, dict) and entry.get('key') == key:
            return entry
    return None


def forwarded(status, key):
    """Whether every Remote Play port of the PS5 is forwarded, and the ports that failed."""
    wanted = set(REMOTE_PLAY)
    failed = []
    for forward in status.get('forwards') or []:
        if not isinstance(forward, dict) or forward.get('peer') != key:
            continue
        entry = (forward.get('protocol'), forward.get('port'))
        if entry in wanted:
            wanted.discard(entry)
            if forward.get('error'):
                failed.append(entry[1])
    return not wanted, sorted(failed)
