"""The only console control transport. Numeric LAN addresses, no proxies or DNS.
Away from home the same requests travel through Orbit Link's forward of the
helper's port on 127.0.0.1; the console keeps its home address as its identity."""
import http.client
import ipaddress
import json
import socket
import threading

from .i18n import tr

PORT = 34179
NETWORKS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class FlowError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def lan_address(value):
    try:
        address = ipaddress.IPv4Address(value)
    except (ipaddress.AddressValueError, TypeError):
        raise FlowError("address", tr("Enter your PS5’s local IPv4 address, as shown in its network settings.")) from None
    if not any(address in network for network in NETWORKS):
        raise FlowError("address", tr("Use a private local address. Orbit Play does not connect over the internet."))
    return str(address)


# Header for each Orbit Link setup field, and its longest accepted value.
LINK_FIELDS = {"server": ("X-Orbit-Play-Link-Server", 159), "network": ("X-Orbit-Play-Link-Network", 47),
               "code": ("X-Orbit-Play-Link-Code", 31)}


class Helper:
    def __init__(self, host, token=""):
        self.host = lan_address(host)
        self.token = token
        # Set to ("127.0.0.1", port) to reach the helper through Orbit Link.
        self.via = None
        self.timeout = 6
        self._conn_lock = threading.Lock()
        self._conn = None
        self._conn_target = None

    def close(self):
        with self._conn_lock:
            self._close_conn_locked()

    def _close_conn_locked(self):
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._conn_target = None

    def link(self, method, action="", **fields):
        """The helper's Orbit Link routes: status, setup, invite, leave."""
        headers = {}
        for name, value in fields.items():
            header, longest = LINK_FIELDS[name]
            if value:
                if not isinstance(value, str) or len(value) > longest or not value.isprintable() or not value.isascii():
                    raise FlowError("link_field", tr("Check the Orbit Link server address."))
                headers[header] = value
        return self.request(method, "/v1/link" + ("/" + action if action else ""), extra=headers, limit=65536)

    def request(self, method, path, code=None, proof=None, extra=None, limit=8192):
        headers = {"X-Orbit-Play-Client": "1", "Connection": "keep-alive", **(extra or {})}
        if proof is not None:
            if not isinstance(proof, str) or len(proof) != 64 or any(c not in '0123456789abcdef' for c in proof):
                raise FlowError("review_required", tr("Review setup again before confirming."))
            headers["X-Orbit-Play-Review"] = proof
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if code is not None:
            if not isinstance(code, str) or len(code) != 6 or not code.isascii() or not code.isdigit():
                raise FlowError("code", tr("Enter the six-digit Orbit Play code from your PS5 notification."))
            headers["X-Orbit-Play-Code"] = code
        address, port = self.via or (self.host, PORT)
        target = (address, port)
        with self._conn_lock:
            for attempt in range(2):
                reused = self._conn is not None and self._conn_target == target
                if not reused:
                    self._close_conn_locked()
                    connection = http.client.HTTPConnection(address, port, timeout=self.timeout)
                    self._conn = connection
                    self._conn_target = target
                else:
                    connection = self._conn
                    connection.timeout = self.timeout
                    if connection.sock is not None:
                        connection.sock.settimeout(self.timeout)
                try:
                    connection.request(method, path, headers=headers)
                    if connection.sock is not None:
                        try:
                            connection.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                        except OSError:
                            pass
                    response = connection.getresponse()
                    raw = response.read(limit + 1)
                    close_hdr = (response.getheader("Connection") or "").lower()
                    if close_hdr == "close" or response.will_close:
                        self._close_conn_locked()
                    if len(raw) > limit:
                        self._close_conn_locked()
                        raise FlowError("protocol", tr("The helper returned an unexpected response."))
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise ValueError()
                    if response.status >= 400 and path.startswith("/v1/link") and data.get("ok") is False:
                        # Orbit Link's own text can quote its server; show a fixed message instead.
                        raise FlowError("link_refused", {
                            "/v1/link/setup": tr("The PS5 could not join Orbit Link. Check that it is connected to the internet and that the server address is right."),
                            "/v1/link/invite": tr("The PS5 could not get a code from its Orbit Link server. Check that it is connected to the internet."),
                        }.get(path, tr("Orbit Link on the PS5 could not do that. Try again.")))
                    if response.status >= 400:
                        code = data.get("code", "helper")
                        # Only display our known protocol messages, never arbitrary LAN content.
                        messages = {
                            "setup_unavailable": tr("This PS5 helper does not offer account setup. No setup changes were made."),
                            "review_required": tr("The review expired or console settings changed. Review setup again."),
                            "snapshot_failed": tr("The helper could not read all account settings. Nothing was written. Export diagnostics from Console setup → Profile & connection options."),
                            "configuration_unsupported": tr("This profile's settings format is not supported. Nothing was changed. Export diagnostics from Console setup → Profile & connection options."),
                            "backup_failed": tr("The helper could not back up the account settings. Check console storage before retrying setup."),
                            "backup_invalid": tr("The account-settings backup could not be verified. It was left untouched."),
                            "no_backup": tr("There is no Orbit Play account-settings backup for this profile."),
                            "already_prepared": tr("This profile already has a setup backup. Restart the PS5, or choose Restore account settings in Console setup → Profile & connection options."),
                            "recovery_required": tr("Setup was interrupted. Choose Restore account settings in Console setup → Profile & connection options before continuing."),
                            "restore_conflict": tr("Account settings changed after setup. Restore stopped to preserve those changes."),
                            "locked": tr("Enter the code from the PS5 notification to trust this computer."),
                            "code": tr("That code did not match. Check the PS5 notification."),
                            "rate_limit": tr("Too many code attempts. Wait one minute before trying again."),
                            "inactive": tr("Log into the user you want to play as on your PS5."),
                            "activation_required": tr("Set up Remote Play to create a local account ID for this PS5 profile."),
                            "busy": tr("The PS5 is already preparing a pairing request. Wait for it to finish."),
                            "user_changed": tr("The active PS5 user changed. Find the console again before pairing."),
                            "native_error": tr("The PS5 Remote Play API returned an error. Export diagnostics from Console setup → Profile & connection options."),
                            "expired": tr("Pairing expired. Try pairing again."),
                            "remote_play_disabled": tr("Enable Remote Play for this profile using its existing account ID."),
                            "session_expired": tr("The PS5 profile or connection changed. Find the console again before playing."),
                            "live_failed": tr("The helper could not prepare the live connection. Export diagnostics from Console setup → Profile & connection options before retrying."),
                            "live_recovery": tr("The helper could not restore its temporary connection settings. Stop playback and export diagnostics before restarting the helper."),
                            "link_home": tr("Set up play away from home while this computer is on the same network as the PS5."),
                            "link_key": tr("The PS5 could not save this computer’s key for play away from home. Check its storage, then try again."),
                            "link_busy": tr("Orbit Link on the PS5 is busy. Try again in a moment."),
                            "link_unavailable": tr("Orbit Link could not start on the PS5. Restart the PS5 and run the helper again."),
                            "route": tr("This PS5 helper does not include play away from home. Update the helper on your PS5."),
                            "streaming": tr("Someone is streaming from this PS5 or pairing with it. Stop that first, or wait a minute."),
                            "game": tr("That game is no longer installed on the PS5."),
                            "game_failed": tr("The PS5 could not start that game."),
                            "power_failed": tr("The PS5 could not be turned off from here."),
                        }
                        raise FlowError(code if code in messages else "helper", messages.get(code, tr("The PS5 helper could not complete that request.")))
                    return data
                except (OSError, http.client.HTTPException) as error:
                    self._close_conn_locked()
                    if reused and attempt == 0:
                        continue
                    if self.via:
                        raise FlowError("unreachable", tr("The PS5 is not answering through Orbit Link. Keep it on with the Orbit Play helper running.")) from None
                    failure = FlowError("unreachable", tr("The helper is not responding. Keep the PS5 on the same network and run orbit-play.elf."))
                    # Something at this address answered: probably the PS5, at home, without its helper.
                    failure.refused = isinstance(error, ConnectionRefusedError)
                    raise failure from None
                except (ValueError, UnicodeError):
                    self._close_conn_locked()
                    raise FlowError("protocol", tr("This address did not return a valid Orbit Play helper response.")) from None

    def unlock(self, code):
        result = self.request("POST", "/v1/unlock", code)
        token = result.get("token", "")
        if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
            raise FlowError("protocol", tr("The helper returned an invalid device token."))
        self.token = token
