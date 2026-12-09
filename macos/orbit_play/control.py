#!/usr/bin/env python3
"""Press the Orbit Play player's controller buttons from a script, whichever app is in front.

Turn on "Let other apps on this computer control the player" in Orbit Play's
playback settings and start a stream, then:

  {prog} press cross            press and release (100 ms)
  {prog} press circle 250       hold for 250 ms, then release
  {prog} hold down [ms]         hold until release, or for ms
  {prog} release down|all       'all' also centres both sticks
  {prog} stick left 0 -1 500    left stick fully up for 500 ms
  {prog} status

Choose the PS5 on every command: put --state-dir DIR before the command, or
set ORBIT_PLAY_STATE_DIR. DIR is the folder of the copy of Orbit Play that
streams that PS5: ~/Library/Application Support/Orbit Play on a Mac,
~/.config/orbit-play on Linux or %APPDATA%\\Orbit Play on Windows for the normal
copy, or the --state-dir another copy was started with. Without a choice the command refuses, so a forgotten
setting never presses buttons on another PS5:

  {prog} --state-dir ~/OrbitPlay/ps5-b press cross
  ORBIT_PLAY_STATE_DIR=~/OrbitPlay/ps5-b {prog} press cross

Buttons: cross circle square triangle up down left right l1 r1 l2 r2 l3 r3
options create ps touchpad. Stick x and y go from -1 to 1 (y -1 is up).
A timed command returns once it has been released. Prints the player's JSON
reply. Exit status: 0 done, 1 refused (or no PS5 chosen), 2 no player is listening.
"""
# Standard library only, and no imports from the rest of the app: the built app runs this as
# `OrbitPlay control`, and the file also works on its own, copied anywhere as orbit-player-control.
import json
import os
from pathlib import Path
import socket
import sys

SOCKET_NAME = 'player-input.sock'
TOKEN_NAME = 'player-input.token'
PORT_NAME = 'player-input.port'


def connect(folder):
    """The player's channel: its private Unix socket on Mac and Linux; on Windows the port of
    this computer that the player wrote beside its token."""
    saved = folder / PORT_NAME
    if saved.exists():
        port = int(saved.read_text().strip())
        if not 1 <= port <= 65535:
            raise ValueError('port')
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        address = ('127.0.0.1', port)
    elif hasattr(socket, 'AF_UNIX'):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        address = str(folder / SOCKET_NAME)
    else:
        raise FileNotFoundError(PORT_NAME)
    try:
        client.settimeout(20)
        client.connect(address)
    except OSError:
        client.close()
        raise
    return client


def send(words, folder):
    """Send one command to the player whose state folder is `folder`; returns (exit status, reply)."""
    folder = Path(folder).expanduser()
    try:
        token = (folder / TOKEN_NAME).read_text().strip()
        client = connect(folder)
        try:
            client.sendall((' '.join([token, *words]) + '\n').encode('ascii', 'replace'))
            reply = b''
            while not reply.endswith(b'\n'):
                chunk = client.recv(4096)
                if not chunk:
                    break
                reply += chunk
        finally:
            client.close()
    except (FileNotFoundError, ConnectionRefusedError, ValueError):
        return 2, {'ok': False, 'error': 'not_running',
                   'hint': 'Turn on "Let other apps on this computer control the player" in playback settings, '
                           'then start a stream. A stream that was already open needs restarting.'}
    except OSError as failure:
        return 2, {'ok': False, 'error': 'not_reachable', 'detail': failure.strerror or str(failure)}
    try:
        answer = json.loads(reply)
    except ValueError:
        return 1, {'ok': False, 'error': 'bad_reply'}
    return (0 if answer.get('ok') else 1), answer


def usage(prog):
    return __doc__.strip().replace('{prog}', prog)


def main(argv, folder=None, prog='orbit-player-control'):
    if argv and argv[0].startswith('--state-dir='):
        folder, argv = argv[0].split('=', 1)[1], argv[1:]
    elif argv[:1] == ['--state-dir']:
        if len(argv) < 2:
            print(usage(prog))
            return 1
        folder, argv = argv[1], argv[2:]
    folder = folder or os.environ.get('ORBIT_PLAY_STATE_DIR') or None
    if not argv or argv[0] in ('-h', '--help', 'help'):
        print(usage(prog))
        return 0 if argv else 1
    if not folder:
        print(json.dumps({'ok': False, 'error': 'no_ps5_chosen',
                          'hint': 'Choose the PS5: set ORBIT_PLAY_STATE_DIR, or put --state-dir DIR before the command.'}))
        return 1
    status, answer = send(argv, folder)
    print(json.dumps(answer))
    return status


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
