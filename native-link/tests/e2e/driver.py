"""End-to-end checks, run in the control container by run.sh.

Each command prints PASS/FAIL lines and exits non-zero if a check failed.
Traffic tests use the Mac's port forwards, bound to 0.0.0.0 for the test, so
every byte goes: control -> Mac's Orbit Link -> (direct or relay) -> PS5's
Orbit Link -> stand-in PS5 service, and back.
"""
import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

PUBLIC = ("11.77.0.10", 8080)
OWN = ("11.77.0.11", 8080)
PAGES = {"ps5": ("172.31.1.10", 34180), "mac": ("172.31.2.10", 34180), "mac2": ("172.31.1.11", 34180)}
NAMES = {"ps5": "PS5", "mac": "Mac", "mac2": "Living room Mac"}
MAC = "172.31.2.10"
ROUTER1 = "11.77.0.21"
PASSWORD = "e2e-admin-password"
results = []


def request(host, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection(*host, timeout=30)
    conn.request(method, path, body=body, headers=headers or {})
    response = conn.getresponse()
    return response.status, response.headers, response.read().decode(errors="replace")


def api(node, action, body=None):
    """Calls an action on a device's page."""
    status, _, data = request(PAGES[node], "POST", f"/api/{action}", json.dumps(body or {}), {"Content-Type": "application/json"})
    reply = json.loads(data)
    if status != 200 or not reply.get("ok"):
        raise AssertionError(f"{node} {action}: {reply.get('error', data)}")
    return reply


def api_error(node, action, body):
    status, _, data = request(PAGES[node], "POST", f"/api/{action}", json.dumps(body), {"Content-Type": "application/json"})
    reply = json.loads(data)
    if status == 200:
        raise AssertionError(f"{node} {action} unexpectedly worked")
    return reply["error"]


def status(node):
    return json.loads(request(PAGES[node], "GET", "/api/status")[2])


def peer(node, other):
    for p in status(node).get("peers", []):
        if p["name"] == NAMES[other]:
            return p
    return None


def login(server):
    body = urllib.parse.urlencode({"password": PASSWORD})
    status_code, headers, _ = request(server, "POST", "/login", body, {"Content-Type": "application/x-www-form-urlencoded"})
    cookie = (headers.get("Set-Cookie") or "").split(";")[0]
    if status_code != 303 or not cookie:
        raise AssertionError(f"login failed: {status_code}")
    return cookie


def server_status(server):
    cookie = login(server)
    return json.loads(request(server, "GET", "/api/v2/status", headers={"Cookie": cookie})[2])


def expect(value, message):
    if not value:
        raise AssertionError(message)
    return value


def wait_for(description, predicate, timeout):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except Exception as error:  # keep waiting; report the last problem
            last_error = error
        time.sleep(1)
    raise AssertionError(f"timed out waiting for {description}" + (f" ({last_error})" if last_error else ""))


def check(name, function):
    started = time.time()
    try:
        detail = function()
        results.append((True, name))
        print(f"PASS  {name}" + (f"  ({detail})" if detail else "") + f"  [{time.time() - started:.1f}s]", flush=True)
    except Exception as error:  # report every failure, keep going
        results.append((False, name))
        print(f"FAIL  {name}: {error}  [{time.time() - started:.1f}s]", flush=True)


def finish():
    failed = [r for r in results if not r[0]]
    print(f"--- {len(results) - len(failed)} passed, {len(failed)} failed", flush=True)
    sys.exit(1 if failed else 0)


# --- traffic through the Mac's forwards ---

def tcp_echo(size, port=9295):
    payload = os.urandom(size)
    with socket.create_connection((MAC, port), timeout=20) as sock:
        sock.settimeout(20)
        received = bytearray()
        sender = threading.Thread(target=sock.sendall, args=(payload,))
        sender.start()
        while len(received) < size:
            chunk = sock.recv(65536)
            if not chunk:
                break
            received += chunk
        sender.join()
    assert bytes(received) == payload, f"echo mismatch: {len(received)} of {size} bytes"


def udp_echo(size, port=9296, tries=4):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(3)
        payload = os.urandom(size)
        for _ in range(tries):
            sock.sendto(payload, (MAC, port))
            try:
                data, _ = sock.recvfrom(65535)
                assert data == payload, "UDP echo mismatch"
                return
            except socket.timeout:
                continue
    raise AssertionError(f"no UDP echo for {size} bytes")


def closed_without_data(port):
    started = time.time()
    try:
        with socket.create_connection((MAC, port), timeout=10) as sock:
            sock.settimeout(10)
            data = sock.recv(64)
    except (ConnectionResetError, ConnectionRefusedError):
        data = b""
    if data:
        raise AssertionError(f"port {port} answered {data!r}")
    return f"closed after {time.time() - started:.1f}s"


def http_get(port, path="/"):
    conn = http.client.HTTPConnection(MAC, port, timeout=20)
    conn.request("GET", path)
    return conn.getresponse().read().decode()


def iperf(*extra):
    result = subprocess.run(["iperf3", "-c", MAC, "-p", "5201", "-t", "5", "-J", *extra], capture_output=True, text=True, timeout=60)
    data = json.loads(result.stdout)
    if "error" in data:
        raise AssertionError(data["error"])
    return data["end"]


def tcp_speed():
    end = iperf()
    return f"{end['sum_received']['bits_per_second'] / 1e6:.0f} Mbit/s"


def udp_speed(rate):
    def run():
        end = iperf("-u", "-b", rate, "-l", "1200")
        summary = end["sum"]
        assert summary["lost_percent"] < 5, f"{summary['lost_percent']:.1f}% lost"
        return f"{summary['bits_per_second'] / 1e6:.0f} Mbit/s, {summary['lost_percent']:.2f}% lost"
    return run


def ftp_passive():
    with socket.create_connection((MAC, 2121), timeout=10) as sock:
        reader = sock.makefile("rb")
        reader.readline()
        sock.sendall(b"PASV\r\n")
        line = reader.readline().decode()
    assert "(10,77,0,2,195,80)" in line, line.strip()
    return line.strip()


def add_forwards(bind="0.0.0.0"):
    key = peer("mac", "ps5")["key"]
    api("mac", "add-forward", {"peer": key, "preset": "remote-play", "bind": bind})
    for protocol, port in [("tcp", 2121), ("tcp", 9021), ("tcp", 5555), ("tcp", 5201), ("udp", 5201)]:
        api("mac", "add-forward", {"peer": key, "protocol": protocol, "port": port, "bind": bind})
    forwards = wait_for("the forwards to open", lambda: status("mac")["forwards"], 10)
    broken = [f for f in forwards if f["error"]]
    assert not broken, broken
    return f"{len(forwards)} forwards"


def path_to(node, other, wanted):
    def probe():
        p = peer(node, other)
        return p if p and p["path"] == wanted else None
    return probe


# --- commands ---

def setup_public():
    server = f"http://{PUBLIC[0]}:{PUBLIC[1]}"
    codes = {}

    def ps5_creates():
        reply = api("ps5", "setup", {"server": server, "create": "Home"})
        wait_for("PS5 connected", lambda: status("ps5")["server"]["state"] == "connected", 30)
        return reply["message"]
    check("PS5 creates a network on the public server", ps5_creates)

    def mac_joins():
        codes["mac"] = api("ps5", "invite")["code"]
        reply = api("mac", "setup", {"server": server, "code": codes["mac"]})
        return f"code {codes['mac']}: {reply['message']}"
    check("Mac joins with a code from the PS5", mac_joins)

    def code_is_single_use():
        body = json.dumps({"code": codes["mac"], "public_key": base64.b64encode(os.urandom(32)).decode(), "name": "x", "kind": "computer"})
        code, _, data = request(PUBLIC, "POST", "/api/v2/join", body, {"Content-Type": "application/json"})
        assert code == 404, (code, data)
        return json.loads(data)["error"]
    check("a used code is refused", code_is_single_use)

    def mac2_joins():
        code = api("mac", "invite")["code"]
        return api("mac2", "setup", {"server": server, "code": code})["message"]
    check("second Mac joins with a code from the first Mac", mac2_joins)

    def hole_punched():
        p = wait_for("a direct path from the Mac to the PS5", path_to("mac", "ps5", "direct"), 40)
        assert p["endpoint"].startswith(ROUTER1 + ":"), f"expected the PS5's router, got {p['endpoint']}"
        return f"via {p['endpoint']}, {p['rtt_ms']} ms"
    check("Mac and PS5 connect directly through both NAT routers", hole_punched)

    def lan_path():
        p = wait_for("a LAN path from the second Mac to the PS5", path_to("mac2", "ps5", "direct"), 40)
        assert p["endpoint"].startswith("172.31.1.10:"), f"expected the PS5's LAN address, got {p['endpoint']}"
        return f"via {p['endpoint']}"
    check("devices in the same home use the local network", lan_path)

    check("the two Macs connect directly", lambda: wait_for("Mac to Mac", path_to("mac", "mac2", "direct"), 40)["endpoint"])
    check("Mac forwards the PS5's ports", add_forwards)
    finish()


def traffic_full():
    check("Orbit Play helper port (HTTP 34179)", lambda: expect(http_get(34179) == "orbit-play-sim", "wrong body") and None)
    check("Remote Play session port: 1 MB TCP echo (9295)", lambda: tcp_echo(1024 * 1024))
    for size in (64, 1200, 1400, 4000, 12000):
        check(f"Remote Play stream port: UDP echo {size} bytes (9296)", lambda size=size: udp_echo(size))
    check("UDP echo on 9297", lambda: udp_echo(500, 9297))

    def parallel():
        errors = []

        def one():
            try:
                tcp_echo(64 * 1024)
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=one) for _ in range(24)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert not errors, errors[0]
        return "24 connections"
    check("24 parallel TCP connections", parallel)
    check("closed port on the PS5 closes the connection (5555)", lambda: closed_without_data(5555))
    check("payload loader blocked by default (9021)", lambda: closed_without_data(9021))

    def loader_switch():
        api("ps5", "loader", {"allow": True})
        with socket.create_connection((MAC, 9021), timeout=10) as sock:
            sock.settimeout(10)
            assert sock.recv(64) == b"LOADER\n"
        api("ps5", "loader", {"allow": False})
        return "allowed on the PS5's page, then blocked again"
    check("PS5 page switches the loader at once", loader_switch)
    check("payload loader blocked again", lambda: closed_without_data(9021))
    check("FTP passive reply shows the PS5's Orbit Link address", ftp_passive)
    check("TCP throughput, direct", tcp_speed)
    check("UDP at 40 Mbit/s, direct (Remote Play-like stream)", udp_speed("40M"))

    def dashboard():
        def reported():
            data = server_status(PUBLIC)
            devices = [d for n in data["networks"] for d in n["devices"]]
            online = [d["name"] for d in devices if d["online"]]
            mac = next(d for d in devices if d["name"] == "Mac")
            paths = [p["path"] for p in mac["live"]["paths"]]
            assert data["relay"] is False
            return (online, paths) if len(online) == 3 and paths == ["direct", "direct"] else None
        online, paths = wait_for("the dashboard to show 3 devices with direct paths", reported, 30)
        return f"{len(online)} online, Mac reports {paths}"
    check("public server dashboard sees the devices and their direct paths", dashboard)
    finish()


def traffic_basic():
    check("TCP echo 256 KB", lambda: tcp_echo(256 * 1024))
    check("UDP echo 1200 bytes", lambda: udp_echo(1200))
    finish()


def expect_path(node, other, wanted, timeout):
    check(f"{node} -> {other} path becomes {wanted}", lambda: (lambda p: f"{p['path']} {p.get('endpoint') or ''}")(
        wait_for(f"{wanted} path", path_to(node, other, wanted), float(timeout))))
    finish()


def expect_not_direct(node, other, seconds):
    def stays():
        deadline = time.time() + float(seconds)
        while time.time() < deadline:
            p = peer(node, other)
            assert p and p["path"] != "direct", f"became direct via {p and p['endpoint']}"
            time.sleep(1)
        return f"still {p['path']} after {seconds}s"
    check(f"{node} -> {other} cannot connect directly", stays)
    finish()


def expect_server(node, wanted, timeout):
    check(f"{node} server state becomes {wanted}",
          lambda: wait_for(wanted, lambda: status(node)["server"]["state"] == wanted, float(timeout)) and wanted)
    finish()


def expect_no_traffic():
    def blocked():
        try:
            udp_echo(200, tries=2)
        except AssertionError:
            return "no path, as expected without a relay"
        raise AssertionError("traffic still flows")
    check("without a relay, blocked networks cannot connect", blocked)

    def page_hint():
        body = request(PAGES["mac"], "GET", "/")[2]
        assert "Looking for a direct connection" in body and "own Orbit Link server" in body, "hint missing"
        return "the Mac's page explains it"
    check("the page explains a missing direct path", page_hint)
    finish()


def setup_own():
    server = f"http://{OWN[0]}:{OWN[1]}"
    for node in ("ps5", "mac", "mac2"):
        check(f"{node} leaves the public network", lambda node=node: api(node, "leave")["message"])
    check("all devices forgot the network", lambda: expect(all(not status(n)["configured"] for n in PAGES), "still configured") and None)
    check("own server refuses new networks from devices",
          lambda: api_error("ps5", "setup", {"server": server, "create": "Mine"}))

    codes = {}

    def dashboard_code():
        cookie = login(OWN)
        status_code, _, data = request(OWN, "POST", "/api/v2/networks", json.dumps({"name": "Own"}),
                                       {"Content-Type": "application/json", "Cookie": cookie})
        assert status_code == 200, data
        codes["ps5"] = json.loads(data)["code"]
        return codes["ps5"]
    check("own server dashboard creates a network and a code", dashboard_code)
    check("PS5 joins the own server with the dashboard's code", lambda: api("ps5", "setup", {"server": server, "code": codes["ps5"]})["message"])
    check("Mac joins with a code from the PS5",
          lambda: api("mac", "setup", {"server": server, "code": api("ps5", "invite")["code"]})["message"])
    check("Mac and PS5 connect directly", lambda: wait_for("direct", path_to("mac", "ps5", "direct"), 40)["endpoint"])
    check("Mac forwards the PS5's ports", add_forwards)
    finish()


def traffic_relay():
    check("1 MB TCP echo through the relay", lambda: tcp_echo(1024 * 1024))
    for size in (1200, 12000):
        check(f"UDP echo {size} bytes through the relay", lambda size=size: udp_echo(size))
    check("TCP throughput through the relay", tcp_speed)
    check("UDP at 20 Mbit/s through the relay", udp_speed("20M"))

    def relayed():
        data = server_status(OWN)
        total = sum((d["live"] or {}).get("relayed_bytes", 0) for n in data["networks"] for d in n["devices"])
        assert total > 1_000_000, total
        return f"{total / 1e6:.0f} MB relayed"
    check("own server dashboard counts relayed traffic", relayed)
    finish()


def restart(node):
    check(f"{node} restarts", lambda: api(node, "restart")["message"])
    finish()


def expect_mapping(node, timeout):
    check(f"{node}'s router forwards its port", lambda: wait_for("a port mapping", lambda: status(node)["port_mapping"], float(timeout)))
    finish()


def remove_mac():
    def remove():
        cookie = login(OWN)
        data = json.loads(request(OWN, "GET", "/api/v2/status", headers={"Cookie": cookie})[2])
        mac = next(d for n in data["networks"] for d in n["devices"] if d["name"] == "Mac")
        status_code, _, _ = request(OWN, "POST", f"/devices/{mac['id']}/remove", "", {"Cookie": cookie})
        assert status_code == 303, status_code
        wait_for("the Mac to forget its network", lambda: not status("mac")["configured"], 30)
        wait_for("the PS5 to drop the Mac", lambda: peer("ps5", "mac") is None, 30)
        return "removed in the dashboard; the Mac was told and the PS5 dropped it"
    check("removing a device in the dashboard", remove)
    finish()


if __name__ == "__main__":
    command, args = sys.argv[1], sys.argv[2:]
    commands = {
        "setup-public": setup_public,
        "traffic-full": traffic_full,
        "traffic-basic": traffic_basic,
        "expect-path": expect_path,
        "expect-server": expect_server,
        "expect-no-traffic": expect_no_traffic,
        "setup-own": setup_own,
        "traffic-relay": traffic_relay,
        "remove-mac": remove_mac,
        "restart": restart,
        "expect-mapping": expect_mapping,
        "expect-not-direct": expect_not_direct,
    }
    if command not in commands:
        sys.exit(__doc__)
    commands[command](*args)
