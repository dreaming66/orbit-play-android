# How Orbit Link works

## Parts

| Part | Where | What it does |
| --- | --- | --- |
| `link-server` | a server, in Docker | Networks and join codes, introduces devices, optional relay, dashboard |
| `link-ps5` + `ps5/` | inside the Orbit Play helper (`orbit-play.elf`) | Runs the device engine on the console and serves its ports |
| `link-node` | macOS, Linux, Windows; bundled with the Orbit Play app | The same engine as a program; forwards other devices' ports to this computer |
| `link-core` | inside both | Sessions, path discovery, userspace TCP/IP stack, port forwarding, setup page (or, embedded, actions for the host program) |
| `link-proto` | shared | Messages between devices and servers |

## Networks and addresses

A server holds any number of networks. A network is a group of devices that can
reach each other; there are no user accounts. The first device creates a
network (on servers that allow it) or joins one with a code from the dashboard.
Every device in a network can create one-time codes for more devices and remove
devices.

Inside a network each device has an address in `10.77.0.0/24` (`.1` is the
server). These addresses only exist inside the Orbit Link engines, so they
never clash with the local network, and every network uses the same range.

## Joining

The device generates its own key pair and sends `POST /api/v2/join` with its
public key and a code (or the name of a new network) over HTTPS or HTTP. The
server answers with the device's address, the server's public key and the UDP
address to use. The private key never leaves the device. The setup is saved in
`orbit-link.json` in the device's data directory.

## One socket, three kinds of traffic

Each device has one UDP socket (port 41701 when free); it reopens it when its
local IP address changes. A device behind a strict router also opens extra
sockets for a few seconds while it searches for a path, and keeps the first one
the other device reaches (see [strict routers](#strict-routers)). On the socket:

1. **The server session.** A WireGuard session with the server. Inside it,
   frames wrapped in a minimal IPv4 header (protocol 253) carry JSON control
   messages and relayed packets. Every 25 s the device sends `hello` with its
   local addresses and how it reaches each peer. The server answers with `me`
   (including the public address it sees) and one `peer` message per other
   device, with the addresses that device might be reached at. When a device's
   addresses change, or it comes back online, the server tells the others at
   once.
2. **Device sessions.** One WireGuard session per pair of devices, end to end.
   The server cannot read them.
3. **Path discovery ("disco").** Small ping and pong messages between devices,
   authenticated with a key both derive from their WireGuard keys.

## Finding a direct path

For each other device, the engine pings every candidate address: the address
the server sees, the device's local network address, a port its router forwards
(see below), and any address packets actually came from. A pong proves the path
works both ways; the fastest one becomes the direct path.

Pinging the other device's public address also opens your own router for
replies from it. To make both sides do that at the same time, a device that
starts searching sends `call_me_maybe` through the server, which tells the
other device to ping back now. Through two ordinary home routers, the paths open
within a second or two.

Pings continue every 5 s on a working path (this also keeps the routers'
mappings open), every 2 s while searching, and every 20 s otherwise, with a new
search every minute. A path without a pong for 16 s is dropped. When a device
comes online in the server's list, or asks through the server to be pinged, a new
search starts at once.

A device that starts a new WireGuard session from another address (it restarted,
or moved to another network) is reached at that address straight away: an
authenticated handshake from it moves the path without waiting for the old one to
time out.

## Strict routers

Strict (symmetric) routers, as on many phone hotspots and mobile networks, give a
device a different public port for each destination. The port the server sees is
then not the one the device uses toward the other device, and pings to it go
nowhere. A device knows its router is strict when the server sees another port
than its own.

After 3 s of searching without a path, toward a device that is online (the
server lists it, or it just asked to be pinged), once per search:

- **Ports nearby.** The other side pings the ports around the strict device's
  public port, nearest first: 1024 ports when its own router keeps its port,
  otherwise 256. Many strict routers hand out ports in sequence.
- **Random ports.** It then pings 1024 random ports, 48 every 250 ms, accepting
  answers for 20 s.
- **Extra ports.** The strict side opens 192 extra UDP sockets and pings the
  other device's public address from each one, every 2 s for up to 20 s. Its
  router gives each its own public port, so a few hundred ports wait to be hit:
  with the random pings above, one is very likely found. The first extra socket
  the other device reaches becomes the device's socket. Nothing is adopted if
  the main socket heard from the device or a direct path already works.

The Docker test (`tests/away/run.sh`) covers a carrier that changes ports in a
range and one that picks every port at random.

## Router port forwarding

Each device asks its router to forward its UDP port, first with UPnP (IGD), then
NAT-PMP. Many home routers allow this by default. The forwarded port accepts
packets from anywhere, so a device behind a strict (symmetric) NAT, as on many
mobile networks, can reach it directly without the port search above. Mappings
are leased for an hour and renewed every 20 minutes.

## Relay

When no direct path works, a device sends its encrypted device-to-device packets
to the server inside its server session, addressed to the other device's public
key. A server with relay forwards them, within the same network only and up to
an optional speed limit. A server without relay forwards only the small
hole-punching messages. Devices switch back to a direct path as soon as one
works.

## When the server is down

Direct paths keep working: devices keep pinging each other and their sessions
are end to end. Each device also saves the last list of peers, so a restarted
device can reach the others before the server answers.

## The PS5 side

The PS5 kernel has no tunnel device, so the payload carries its own network
stack ([smoltcp](https://github.com/smoltcp-rs/smoltcp)):

- **TCP:** when a connection request (SYN) arrives for port *P*, the engine
  first connects to `127.0.0.1:P` on the console. If that is refused, the stack
  answers with a reset, just as a closed port would. If it succeeds, a listening
  socket takes the SYN and data is copied in both directions.
- **UDP:** each remote address and port gets its own local socket connected to
  `127.0.0.1:P`, so replies reach the right sender. Datagrams up to 16 KB are
  fragmented and reassembled.
- **FTP:** on ports 21, 1337 and 2121, `227 Entering Passive Mode` replies are
  rewritten to the PS5's Orbit Link address.
- **Payload loader:** TCP 9021 is refused unless allowed for the device.
- **Local trust:** connections to the console's services come from its loopback
  address. The engine records their local ports (`node::tcp::is_tunnel_port`), so
  the Orbit Play helper can tell them from the console's own browser.

The engine runs inside the Orbit Play helper, built with `panic=abort`: a panic
ends the helper, after its message is written to `orbit-link.log`. The helper's
boot guard then sets the setup aside on its next start (see the
[helper README](../../ps5/README.md#play-away-from-home)).

## The computer side

The node serves nothing by default. Port forwards listen on the computer
(normally `127.0.0.1`) and carry each TCP connection or UDP flow through the
stack to the chosen device's port. A Remote Play preset forwards TCP 9295,
UDP 9295, 9296, 9297 and 9302, and TCP 34179 (the Orbit Play helper). The stack's
outgoing ports for forwards run from 40000 to 60999, starting at a random one, so
a restarted node doesn't reuse a port the console still remembers from an
earlier connection.

## Event loop

The engine is a single-threaded `poll()` loop (`WSAPoll` on Windows) over the
UDP socket, the stack's local sockets and the forward listeners. A second thread
serves the device's page (none when embedded in the Orbit Play helper), and a
third talks to the router for port forwarding.

## PS5 build

The engine is Rust compiled for a custom target
(`ps5/x86_64-ps5-freebsd.json`) with `-Z build-std` into `liblink_ps5.a`, which
the Orbit Play helper links with the PS5 Payload SDK (`../ps5/tools/build-payload.sh`).
The helper calls its C functions (`orbit_link_start`, `orbit_link_call`,
`orbit_link_is_tunnel`) and supplies console notifications. `ps5/platform/`
adapts Rust's standard library to the console's FreeBSD 11-based runtime; its
syscall trampolines serve the helper's own calls too. boringtun is vendored only to build it as an `rlib`
(see `vendor/README.md`).
