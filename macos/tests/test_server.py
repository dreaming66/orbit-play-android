import http.client
import json
import tempfile
import threading
import time
import unittest

from orbit_play.server import Server
from orbit_play.service import Service
from orbit_play.storage import Store


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = Server(Service(Store(self.temp.name)),0)
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.temp.cleanup()

    def request(self,path,headers=None,method="GET",body=None):
        c=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=2)
        c.request(method,path,body=body,headers=headers or {})
        r=c.getresponse();result=(r.status,r.read(),dict(r.headers));c.close();return result

    def test_static_ui_needs_no_secrets(self):
        status,body,headers=self.request("/")
        self.assertEqual(status,200);self.assertIn(b"Connect your console",body)
        self.assertIn(b'<title>Orbit Play</title>',body)
        self.assertNotIn(b'Smoothflow',body)
        self.assertNotIn(self.server.token.encode(),body)
        self.assertIn("frame-ancestors 'none'",headers["Content-Security-Policy"])

    def test_state_requires_token(self):
        self.assertEqual(self.request("/api/state")[0],401)
        self.assertEqual(self.request("/api/state",{"Authorization":"Bearer "+self.server.token})[0],200)

    def test_brand_and_font_assets_are_public_but_paths_are_allowlisted(self):
        for path, mime, signature in [
            ('/brand/orbit-mark.png', 'image/png', b'\x89PNG'),
            ('/brand/orbit-play-wordmark.png', 'image/png', b'\x89PNG'),
            ('/brand/bitpress-background.png', 'image/png', b'\x89PNG'),
            ('/fonts/PixelifySans.ttf', 'font/ttf', b'\x00\x01\x00\x00'),
        ]:
            with self.subTest(path=path):
                status, body, headers = self.request(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers['Content-Type'], mime)
                self.assertTrue(body.startswith(signature))
        headers = {'Authorization': 'Bearer ' + self.server.token}
        for path in ('/brand/../../smoothflow/storage.py', '/fonts/../app.js', '/brand/missing.png',
                     '/brand/smoothflow-s.png', '/brand/smoothflow-wordmark.png'):
            with self.subTest(path=path):
                self.assertEqual(self.request(path, headers)[0], 404)

    def test_rebinding_and_cross_origin_rejected(self):
        for headers in [{"Host":"attacker.invalid"},{"Origin":"https://attacker.invalid"}]:
            headers["Authorization"]="Bearer "+self.server.token
            self.assertEqual(self.request("/api/state",headers)[0],403)

    def test_form_posts_rejected(self):
        status,_,_=self.request("/api/find",{"Authorization":"Bearer "+self.server.token,"Content-Type":"text/plain"},"POST","{}")
        self.assertEqual(status,400)

    def test_path_traversal_not_served(self):
        status,_,_=self.request("/../smoothflow/storage.py",{"Authorization":"Bearer "+self.server.token})
        self.assertEqual(status,404)

    def test_controls_layout_is_served_and_saved_through_the_api(self):
        auth = {"Authorization": "Bearer " + self.server.token}
        self.assertEqual(self.request("/api/controls")[0], 401)
        status, body, _ = self.request("/api/controls", auth)
        info = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(info["actions"][0], ["up", "D-pad up"])
        self.assertEqual(info["defaults"]["stats"], ["F"])
        self.assertNotIn("F1", info["keys"])
        # Every key in use, up to three per action.
        names = sorted(info["keys"])
        layout = {action: names[3 * index:3 * index + 3] for index, (action, _) in enumerate(info["actions"])}
        body = json.dumps({"keys": layout, "mouse_aim": True, "mouse_sensitivity": 7})
        headers = dict(auth, **{"Content-Type": "application/json"})
        self.assertEqual(self.request("/api/settings", headers, "POST", body)[0], 202)
        for _ in range(100):
            if not self.server.service.busy:
                break
            time.sleep(.02)
        self.assertEqual(self.server.service.preferences["keys"], layout)
        clash = json.dumps({"keys": dict(info["defaults"], cross=["W"])})
        status, body, _ = self.request("/api/settings", headers, "POST", clash)
        self.assertEqual(status, 409)
        self.assertIn("more than one action", json.loads(body)["message"])
        self.assertEqual(self.request("/api/settings", headers, "POST", "{" + " " * 4096 + "}")[0], 400)
