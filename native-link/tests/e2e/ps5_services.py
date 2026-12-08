"""Stand-ins for PS5 services, bound to localhost like the real ones are
reached by Orbit Link. Ports match the console: Remote Play 9295 (TCP) and
9296/9297 (UDP), the Orbit Play helper 34179, the payload loader 9021, FTP 2121."""
import socket
import socketserver
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Echo(socketserver.BaseRequestHandler):
    def handle(self):
        while data := self.request.recv(65536):
            self.request.sendall(data)


class Loader(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.sendall(b"LOADER\n")


class Ftp(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.sendall(b"220 ready\r\n")
        while line := self.request.recv(1024):
            if line.upper().startswith(b"PASV"):
                self.request.sendall(b"227 Entering Passive Mode (127,0,0,1,195,80).\r\n")
            elif line.upper().startswith(b"QUIT"):
                self.request.sendall(b"221 bye\r\n")
                return
            else:
                self.request.sendall(b"200 ok\r\n")


class Helper(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"orbit-play-sim"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def tcp(port, handler):
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    server = socketserver.ThreadingTCPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()


def udp_echo(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", port))

    def loop():
        while True:
            data, sender = sock.recvfrom(65535)
            sock.sendto(data, sender)

    threading.Thread(target=loop, daemon=True).start()


tcp(9295, Echo)
tcp(9021, Loader)
tcp(2121, Ftp)
udp_echo(9296)
udp_echo(9297)
ThreadingHTTPServer(("127.0.0.1", 34179), Helper).serve_forever()
