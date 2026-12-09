import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets

from . import controls
from .helper import FlowError
from .i18n import tr
from .service import ROOT


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, service, port=41877):
        self.service = service
        self.token = secrets.token_hex(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.origin = f"http://127.0.0.1:{self.server_port}"
        self.url = self.origin + "/#" + self.token


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # URLs and raw engine output are not diagnostic logs.

    def setup(self):
        super().setup()
        self.connection.settimeout(6)

    def reply(self, status, data, mime="application/json"):
        body = json.dumps(data).encode() if mime == "application/json" else data
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self, auth=True):
        for name in ("Host", "Origin", "Authorization", "Content-Length", "Content-Type"):
            if len(self.headers.get_all(name, [])) > 1:
                self.reply(400, {"message": "Duplicate header."})
                return False
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.reply(403, {"message": "Invalid local host."})
            return False
        origin = self.headers.get("Origin")
        if origin and origin != self.server.origin:
            self.reply(403, {"message": "Invalid origin."})
            return False
        if auth and not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + self.server.token):
            self.reply(401, {"message": tr("Open Orbit Play from its app or launch command to reconnect.")})
            return False
        return True

    def do_GET(self):
        public = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                  "/style.css": ("style.css", "text/css; charset=utf-8"),
                  "/brand/orbit-mark.png": ("brand/orbit-mark.png", "image/png"),
                  "/brand/orbit-play-wordmark.png": ("brand/orbit-play-wordmark.png", "image/png"),
                  "/brand/bitpress-background.png": ("brand/bitpress-background.png", "image/png"),
                  "/fonts/PixelifySans.ttf": ("fonts/PixelifySans.ttf", "font/ttf")}
        if not self.allowed(auth=self.path not in public):
            return
        if self.path in public:
            name, mime = public[self.path]
            self.reply(200, (ROOT / "web" / name).read_bytes(), mime)
        elif self.path == "/api/state":
            self.reply(200, self.server.service.snapshot())
        elif self.path == "/api/controls":
            # Names are shown in the interface language; the identifiers beside them never change.
            names = controls.ACTION_NAMES | {"": controls.NOTHING}
            self.reply(200, {"actions": [[action, tr(name)] for action, name in controls.ACTIONS],
                             "defaults": controls.default_keymap(), "keys": sorted(controls.KEY_NAMES),
                             "labels": {key: tr(name) for key, name in controls.LABELS.items()}, "max_keys": controls.MAX_KEYS,
                             "pad_buttons": [[button, tr(name), usual] for button, name, usual in controls.PAD_BUTTONS],
                             "pad_actions": [[action, tr(names[action])] for action in controls.PAD_ACTIONS]})
        elif self.path == "/api/i18n":
            self.reply(200, self.server.service.languages())
        elif self.path == "/api/controller":
            self.reply(200, self.server.service.controller_state())
        elif self.path == "/api/diagnostics":
            self.reply(200, self.server.service.diagnostics())
        elif self.path == "/api/helper":
            payload = ROOT / "resources/orbit-play.elf"
            if not payload.is_file() and ROOT == Path(__file__).resolve().parent.parent:
                fallback = ROOT.parent / "app/src/main/assets/orbit-play.elf"
                if fallback.is_file():
                    payload = fallback
            if payload.is_file():
                self.reply(200, payload.read_bytes(), "application/octet-stream")
            else:
                self.reply(404, {"message": "Run make helper from the Orbit Play repository root to build and copy the PS5 helper."})
        else:
            self.reply(404, {"message": "Not found."})

    def do_POST(self):
        if not self.allowed():
            return
        if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Type") != "application/json":
            self.reply(400, {"message": "JSON is required."})
            return
        try:
            raw_size = self.headers.get("Content-Length", "")
            if not raw_size.isascii() or not raw_size.isdecimal():
                raise ValueError()
            size = int(raw_size)
            # The largest request is a full key layout from Controls.
            if size < 2 or size > 4096:
                # Refused, unused. A body a little over the limit is still taken in, so
                # the refusal reaches the client: Windows resets a connection that
                # closes with data unread, and the reset can discard the reply.
                if 4096 < size <= 65536:
                    self.rfile.read(size)
                raise ValueError()
            values = json.loads(self.rfile.read(size))
            if not isinstance(values, dict):
                raise ValueError()
            if not self.path.startswith("/api/"):
                raise ValueError()
            self.server.service.start(self.path[5:], values)
            self.reply(202, self.server.service.snapshot())
        except (ValueError, UnicodeError):
            self.reply(400, {"message": "Invalid request."})
        except FlowError as error:
            self.reply(409, {"message": str(error), "error": error.code})
