import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import sys
import threading
import unittest

from orbit_play import metal_video
from orbit_play.helper import Helper


class HelperKeepAliveTests(unittest.TestCase):
    def test_reuses_persistent_connection_and_recovers_on_close(self):
        connections = []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            calls_on_conn = 0

            def log_message(self, *args):
                pass

            def setup(self):
                super().setup()
                connections.append(1)

            def do_GET(self):
                self.calls_on_conn += 1
                body = json.dumps({'ok': True, 'path': self.path}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                if self.path == '/v1/close':
                    self.send_header('Connection', 'close')
                else:
                    self.send_header('Connection', 'keep-alive')
                self.end_headers()
                self.wfile.write(body)

        server = HTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            helper = Helper('10.23.0.2')
            helper.via = ('127.0.0.1', server.server_port)
            try:
                self.assertEqual(helper.request('GET', '/v1/health')['ok'], True)
                self.assertEqual(helper.request('GET', '/v1/status')['path'], '/v1/status')
                self.assertEqual(len(connections), 1)
                self.assertEqual(helper.request('GET', '/v1/close')['path'], '/v1/close')
                self.assertEqual(helper.request('GET', '/v1/games')['path'], '/v1/games')
                self.assertEqual(len(connections), 2)
            finally:
                helper.close()
        finally:
            server.shutdown()
            server.server_close()


class MetalVideoTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == 'darwin', 'Metal renderer is macOS-only')
    def test_metal_dylib_and_videotoolbox_bindings_load(self):
        self.assertTrue(metal_video.available())
        from chiaki_py.lib import VulkanFrame
        for prop in ('cv_pixel_buffer', 'color_trc', 'colorspace', 'color_range'):
            self.assertTrue(hasattr(VulkanFrame, prop), prop)
