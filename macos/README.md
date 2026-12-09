# Orbit Play for Mac

The Mac companion for Orbit Play's PS5 helper: trust the Mac once,
exchange the account ID and Remote Play PIN internally, then open a native player
powered by Chiaki. No PSN login or Sony API call is used by the app's local flow.
At home the PS5 only needs the LAN, even when internet access is blocked; play away
from home needs both devices online.

Orbit Play for Mac is fully open source under **AGPL-3.0-only**. This repository
contains the application source, interface, tests, and build tools. There are no
payments, licence activation checks, or paid resolution tiers.

The player uses the `chiaki-py` library and its included Chiaki engine. **Users do
not need to install the separate Chiaki-ng application.** Library dependencies
are installed by `make setup` for this development build. The PS5 helper lives in [`../ps5`](../ps5) in this repository under GPL-3.0-or-later.

**Beta, tested on PS5 firmware 13.60.** Pairing, long sessions with keyboard
controls, reconnects, two users and every playback quality setting have passed
on the test console, as have wired and Bluetooth DualSense controllers and
account setup with recovery on a fresh profile. Play away from home has passed
with a Mac, including set up from anywhere and a PS5 on a phone hotspot; Windows
and Linux computers away from home are untested. Account setup stays labelled
experimental. Other firmware can try
Orbit Play; the console's firmware is listed under **Settings** on the main menu.

## Run

Commands in this guide run from `app/`. The [root guide](../README.md) provides
combined setup, test and release commands.

Requires Apple Silicon and Python 3.14 with the patched
`chiaki-py` engine. Install the [native build prerequisites](../docs/NATIVE_ENGINE.md)
before `make setup`; setup builds and verifies the controller initialization fix.
Dependencies are
downloaded during setup; runtime update checks, documentation fetching, and SDL
binary downloads are disabled in the player. The portable app requires
**macOS 15+**: its own native builds target macOS 15, and packaging checks every
other native file against the macOS 15 SDK (`tools/macos-compat.py`), because a
wheel's platform tag alone does not prove compatibility. That check needs
Command Line Tools or Xcode with `MacOSX15.sdk`.

```sh
make setup
make desktop
```

`make run` opens the same interface in your browser on loopback. To build the
portable app for the computer you are on, install the build dependencies and
provide the helper from the `ps5/` component (run `make payload` at the
repository root first):

```sh
.venv/bin/python -m pip install -r requirements-build.txt
make installer HELPER=../ps5/build/orbit-play.elf
```

`make package` builds only the app; `make installer` also creates the
platform's download: a DMG on macOS, an AppImage on Linux, and on Windows a zip
and a setup program (Start menu entry and uninstaller, for one user, unsigned like
the zip).
Output goes to the repository's `dist/<platform>/` (for example
`../dist/macos-arm64/`), with temporary files in `../build/<platform>/`, plus
`SHA256SUMS` and a `.build.json` record that the root release script checks
before including the build. Every build bundles Python, Qt, the
player, controller binaries and the supplied helper, and runs the packaged
self-test, which checks native imports and helper integrity.

On macOS, `tools/verify-mac.py "../dist/macos-arm64/Orbit Play.app"` also relocates
the app, denies network/checkout/Homebrew access for its engine probe, then
checks the loopback interface with a fresh temporary state. Linux builds run in
Docker from `packaging/linux/` (see its `Dockerfile`). Windows builds run on a
Windows x64 machine or VM with the native prerequisites in
[native engine](../docs/NATIVE_ENGINE.md). Builds are not Developer ID signed,
notarized or Authenticode signed. See the [beta release gates](../docs/BETA.md)
before distribution.

Run **`make helper` from the repository root** to build the PS5 component and
copy its ELF into this source app’s resources. Use root `make release` for the
combined DMG, ELF, source archive and checksums. Component build commands do not
deploy anything to the console.

1. Load the jailbreak on the PS5 and log into the user you want to play as. In
   **Console setup**, enter the PS5's IP address and choose **Start helper on
   PS5**: the app sends its included helper through Payload Manager (port 8084)
   or, if that doesn't answer, an ELF loader (port 9021), starts it and waits for
   it. You can also run `orbit-play.elf` yourself and choose **Find console**.
2. Trust the computer using the six-digit helper code shown on the PS5; this is
   not the Remote Play PIN. The PS5 then keeps a key for this computer, so the
   code is entered once.
3. If preparation is needed, review it in the app and confirm only for the
   intended user. On firmware 13.60, pair next. On other firmware, restart the
   PS5 and rerun its helper first. Account setup is experimental. Back up saves independently;
   the helper backs up account settings and NP files, not saves. Existing account
   IDs are retained. Any profile, including the primary profile, can receive a new
   ID after explicit acceptance that existing saves may become inaccessible.
   A new profile avoids risking existing saves.
4. Choose **Pair locally**, then **Start playing**. Registration details stay
   inside the companion and helper. The player opens in its own window.

Pairings are stored separately for each console address and active user. Switching
users rechecks the foreground identity before connecting. Changing an existing
PS5 account ID is not a supported way to transfer a registration. After an IP
address change, pair again.

With the trust code, the helper gives this computer a key of its own and saves it
on the PS5 (the newest eight computers). The app uses that key from then on, so a
restarted helper or PS5 does not ask for a new code. The key stops working when
**Forget computers** is chosen on the PS5's **Trusted computers** page, or when
this computer removes the console; the next connection then asks for the trust
code again. If the PS5 could not save the key, the app says so and the code is
needed again after the helper restarts.

Every PS5 the app has connected to is kept under **Saved consoles** on the Find
step, each with its own key, pairings and, if you give it one, a name. Choose one
to connect to it; **Rename** and **Remove** are beside it. An address that does
not answer, or that was never trusted, is not saved. The app streams from one PS5
at a time: for two streams at once, start a second copy with `--state-dir`. Play
away from home is set up for one saved console at a time.

Once a console is ready, **Start in** lists the games and apps its helper finds
installed, by name. The choice is kept for that console. When a stream opens, the
app asks the helper to start that game once, as the user the stream plays as; if
the PS5 refuses, the stream stays open and the app says so. **The PS5's home
screen** starts nothing.

### Straight into a stream from a shortcut

`--play` makes the app find a saved console, start playing and quit when the
stream ends, for a desktop shortcut or a Steam Deck library entry:

```sh
OrbitPlay --play                         # the console used last
OrbitPlay --play "Living room"           # a saved console by its name, or by its address
OrbitPlay --play "Living room" --game PPSA01234 --power-off
```

`--game` starts in that game instead of the console's saved **Start in** choice,
and `--power-off` turns the PS5 off when the stream ends, for that run only. The
window shows the connection being made. The app quits once the stream has ended
by closing the player; it stays open, saying why, when the console is not paired
yet, asks for its trust code, is called something no saved console is, or the
stream fails. On a Steam Deck, add the AppImage as a non-Steam game and put these
options in its launch options. This has not yet been tried on a Steam Deck.

**Start helper on PS5** checks for a running helper first. If one already answers at
the address, the app uses it; if it is a different version, the app asks you to
stop it in Payload Manager or restart the PS5 first. When Payload Manager answers
but does not confirm the upload, the app reports that. If the launch response
is lost, the app checks whether the helper started without sending it again. The ports are under **Profile & connection options** and are
remembered once a start succeeds.

**Start the helper by itself on the PS5**, also under **Profile & connection
options**, puts the helper on Payload Manager's Autoload list: Payload Manager
then starts it each time the jailbreak loads it, and nothing has to be sent after
a PS5 restart. The app first stores its own helper in Payload Manager, then adds
that one entry; every other payload and pause on the list stays, in its order.
When Autoload is turned off in Payload Manager, the app turns it on only if the
helper is the only payload on the list; otherwise it leaves the switch alone and
tells you to turn Autoload on there. Turning the option off takes only the helper
off the list. A list holding an entry the app can't send back unchanged is left
as it is, with a note to change it in Payload Manager instead. This needs Payload
Manager; an ELF loader alone has no such list. The box shows what Payload Manager
last told this app for that console.

## Playback and recovery

The Bit Press main menu supports arrow keys, Enter and Escape as well as a mouse.
**Start playing** opens console setup until pairing is ready; during a stream it
becomes **Stop playing**. **Playback** opens stream preferences, **Controls** the
player's keyboard and mouse layout, and **Console setup** contains the
address/trust flow, reviewed profile setup and recovery, diagnostics, saved
connections and the update check. All fonts and artwork are bundled locally.

**Playback** offers 360p, 540p, 720p and 1080p; 30/60 fps; 1–50 Mbps; H.264 or
HEVC video; hardware decoding (VideoToolbox on macOS, D3D11VA on Windows, Vulkan
on Linux, falling back to the processor); and controller feedback: rumble
strength, adaptive triggers and DualSense haptics over USB. The default is 720p60
H.264 at 10 Mbps with hardware decoding, normal rumble, triggers and haptics on.
Preferences survive app restarts and apply to the next stream. **Turn the PS5 off
when I stop playing** (off by default) asks the PS5 to turn itself off after you
close the player or choose Stop on a stream that had opened; a stream that failed
or never opened leaves it on. After that the jailbreak has to be loaded again.
The player's stream
statistics (F) show the frame rate, render and total frame time, the packet loss
the engine measured over about the last two seconds, the codec and the decoder.

**Controls** assigns up to three keys or mouse buttons to each PS5 input, the
microphone and the stream statistics; F1 (controls guide) and F2 (mouse aiming)
are fixed. Its **Controller** part shows the controller this computer would play
with while the screen is open: its name, USB cable or Bluetooth, battery, both
sticks, both triggers, each button lighting up while held, and **Test rumble**.
Beside each controller button is the PS5 button it sends, which you can change:
buttons are named by where they sit, as SDL does for every make of controller, so
a face-button swap, a back paddle as L2 or Share as the touchpad click are all
one choice each. Several buttons may send the same input, a button may send
nothing, and a trigger stays analogue while it sends L2 or R2. The check is a
small process of its own (`--controller-check`) that runs only while the screen
is open and never beside a stream, when the player reads the controller. With **Aim with the mouse**, clicking the video hides the pointer and
mouse movement drives the right stick by speed, scaled by the sensitivity. On
Wayland the player opens through XWayland for this, because Wayland doesn't let
apps move the pointer.

In the player, the microphone starts muted every stream; M (or the DualSense's
mute button) turns the computer's default input on and off. A DualSense's
touchpad sends finger positions, so swipes work. When a PS5 profile asks for its
login passcode, Console setup asks for the four digits; the app keeps them in
memory for reconnects until it quits.

**Language**, under **Settings** on the main menu, shows the app in one of 26
languages; **Same as this computer** follows the system's. The player window and
its guide use the same language. The PS5 helper's pages follow the language the
PS5's browser asks for, and its notifications the PS5's system language. Each
language is a catalogue in [`../i18n`](../i18n), keyed by the English text, so a
phrase without a translation shows in English; [`../tools/i18n.py`](../tools/i18n.py)
collects the phrases and checks every catalogue. Arabic is laid out right to
left. Scripts the pixel font has no glyphs for show in the system's font. The
translations were made by machine and have not been read by native speakers.

**Check for updates** (under **Settings**, on by default) asks GitHub's public
releases API for the latest version at most once a day; the main menu then links
to its release page. Stop works during pairing, connection, playback and retry delays.
Network interruptions after a connection can trigger up to three reconnects;
each attempt rechecks the helper and selected user. Closing the player or pressing
Stop never reconnects automatically. A restarted helper still knows this computer
by its saved key.

**Restore account settings** reviews a console-side journal before restoring
known configuration changes. It refuses unexpected later edits and retains an
assigned account ID to protect newer saves. An interrupted preparation requires
reviewed recovery rather than an automatic retry. Restart the console afterward.

## Play away from home

**Console setup → Play away from home → Turn on** connects this computer and the
PS5 through Orbit Link ([`../link`](../link)), on the home network, once. The helper's
built-in Orbit Link engine joins a network on Orbit Play's server, or your own Orbit
Link server under **Use your own Orbit Link server**, invites this computer and gives
it an away key. The app runs the Orbit Link node it bundles as its own process, with
its files in the app's state folder, its API on a free loopback port, and port
forwards of the helper (TCP 34179) and Remote Play (TCP 9295, UDP 9295, 9296, 9297 and 9302)
on `127.0.0.1`. The node stops with the app.

Away from home, **Find console** and **Start playing** work as usual: when the home
address doesn't answer, the app waits for a direct Orbit Link connection to the
PS5, then uses the forwards with the trust, away key and pairing made at home. The
server only introduces the devices, and Orbit Play's server relays nothing, so
networks that block direct connections can't reach the PS5. Strict routers that
change ports, as on phone hotspots, get a port search and extra sockets, so finding
the path can take up to about half a minute (see
[how it works](../link/docs/how-it-works.md#strict-routers)). The status line names
the connection and its measured round-trip time. The PS5 must stay on (not in Rest
Mode), online and running the helper. **Turn off** at home removes the PS5 and this
computer from the network; away from home it removes this computer.

**Not at home? Set up from anywhere** (in Console setup) is for a computer that was
never on the home network. On the PS5, the Orbit Play icon's page links to **Play
away from home**, where **Get a code** shows a one-time away code (30 minutes) with
the trust code. The app joins with that code (and optional own server), reaches the
helper through Orbit Link, unlocks it with the trust code, reads the console's home
address from the helper and asks for an away key, and for a key for home so that no
code is needed there later. Pairing then runs through the forwards like any other
away connection.

**Export diagnostics** saves bounded operation events and numeric native errors.
It excludes console addresses, names, account IDs, PINs, tokens and pairing keys.
Events are also kept in the app's settings folder (`events.log`, with one older
file, each under 50 KB), so the export still explains a failure after the app was
closed and opened again: it lists this run's events, earlier runs' events with
their times, and the PS5 helper's own log when the helper is running and trusted.
The helper's log (`helper.log` beside the trust code file, with one older file)
records when it started, each stream and pairing from start to end with the reason
it ended, and whether its temporary settings were put back. Both logs hold fixed
wording and numbers only.

## Current limits

- A nonzero local account identity and enabled Remote Play are required. On
  firmware 13.60 the helper temporarily prepares the live connection while
  pairing and playing. On other firmware it only turns that profile's Remote
  Play permission on for the length of the stream, through the PS5's own
  functions, and puts it back afterwards; when it can't do that it changes
  nothing and the stream goes on as before. A freshly set up profile there
  still needs a PS5 restart before pairing. The permission step has not yet
  been tested with a console.
- Account migration, wake from rest and HDR aren't supported. Keep the console
  awake and logged in.
- Video uses the engine's CPU frame path: hardware decoding, then a copy to
  system memory for display. Video, audio, keyboard and DualSense (wired and
  Bluetooth) input have been tested on the 13.60 console; HEVC, hardware
  decoding, controller feedback, the microphone, touchpad fingers, custom keys,
  mouse aiming and login passcodes have not yet been tested with a console.
- The `--play` shortcut has not yet been tried on a Steam Deck.
- Controllers other than a DualSense (Xbox, Switch and others, which SDL reads by
  button position) and changed controller buttons have not yet been tested on a
  stream; the controller check has only run against stand-ins.
- Starting the helper by itself through Payload Manager's Autoload, the saved key
  that replaces the trust code after a restart, several saved consoles, the list
  of installed games, starting a game and turning the PS5 off have not yet been
  tested with a console.
- On macOS, DualSense haptics need its audio device set to four channels in
  Audio MIDI Setup; as stereo, haptics become rumble.
- The helper control channel uses local HTTP. Use a trusted LAN. The Mac interface
  binds only to loopback, checks Host/Origin and a per-process token, and restricts
  console destinations to numeric RFC1918 IPv4 addresses; away from home it uses
  only this computer's Orbit Link forwards on `127.0.0.1`.
- Registration material stays in a private per-user application-support directory
  with mode 0700 and files with mode 0600. It is not stored in Chiaki-ng's settings.
  **Forget saved connections** removes Orbit Play's connection records for every
  saved console from this computer, and **Remove** those of one console. Each
  console that answers on the home network is also asked to forget this
  computer's key; one that is off keeps a key nothing uses until **Forget
  computers** is chosen there.

## Development

```sh
make test
node --check web/app.js
```

Tests use fixtures and loopback servers. They never contact a PS5 or Sony service.
From source, the app runs the Orbit Link node from `../link/target/release`
(`cargo build --release -p link-node` in `../link`), or the one named by
`ORBIT_PLAY_LINK_NODE`; packages bundle the node from `make link-nodes`.
The helper protocol is revision 3, documented in [`../ps5/docs/protocol.md`](../ps5/docs/protocol.md). The resolved
Mac dependency set is recorded in `locks/macos-arm64-py314.txt`.

AGPL-3.0-only. See [third-party notices](THIRD_PARTY_NOTICES.md).
