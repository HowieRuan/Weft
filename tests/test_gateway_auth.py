#!/usr/bin/env python3
"""Gateway auth regression tests (requires Node.js).

Starts a dummy upstream and pin_gateway.mjs, then verifies that unauthenticated
clients cannot reach proxied data routes while static assets and the PIN login
flow still work.
Run: python -m unittest discover -s tests -v
"""
import http.server
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATEWAY = os.path.join(ROOT, "tools", "gateway", "pin_gateway.mjs")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Upstream(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path.startswith("/api/"):
            body = b'{"upstream":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/assets/"):
            body = b"window.upstream=true;"
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith("/plugins/"):
            # DSH module bundles use a leading "??" query; the gateway must
            # preserve it while authorizing the path.
            if "??@deepseek-ai/" in self.path:
                body = b"export const plugin = true;"
                self.send_response(200)
                self.send_header("Content-Type", "text/javascript; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
            return
        body = b"<html><body>UPSTREAM-DOCUMENT</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "upstream_session=ok; Path=/; HttpOnly")
        self.end_headers()
        self.wfile.write(body)


class GatewayAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil_which("node"):
            raise unittest.SkipTest("node not available")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.up_port = free_port()
        cls.up = http.server.ThreadingHTTPServer(("127.0.0.1", cls.up_port), Upstream)
        cls.up_thread = threading.Thread(target=cls.up.serve_forever, daemon=True)
        cls.up_thread.start()

        cls.port = free_port()
        pin = os.path.join(cls.tmp.name, "pin.txt")
        with open(pin, "w", encoding="utf-8") as f:
            f.write("1234\n")
        token = os.path.join(cls.tmp.name, "token.txt")
        with open(token, "w", encoding="utf-8") as f:
            f.write("upstream-token-1234567890\n")
        cfg = {
            "pinFile": pin,
            "secretFile": os.path.join(cls.tmp.name, "gateway.secret"),
            "logFile": os.path.join(cls.tmp.name, "gateway.log"),
            "instances": [{
                "name": "local", "label": "local", "auth": "tab",
                "listen": {"host": "127.0.0.1", "port": cls.port},
                "upstream": f"http://127.0.0.1:{cls.up_port}",
                "upstreamHost": f"127.0.0.1:{cls.up_port}",
                "token": {"kind": "file", "path": token},
            }],
        }
        cls.cfg_path = os.path.join(cls.tmp.name, "gateway.json")
        with open(cls.cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        cls.proc = subprocess.Popen(["node", GATEWAY, cls.cfg_path],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                cls.get("/__health")
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("gateway did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.up.shutdown()
        cls.up.server_close()
        cls.tmp.cleanup()

    @classmethod
    def get(cls, path, headers=None):
        req = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}", headers=headers or {})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8", "replace")

    def test_unauthenticated_data_route_is_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/anything")
        self.assertEqual(ctx.exception.code, 401)

    def test_encoded_traversal_is_rejected(self):
        for path in ("/%2e%2e/api/anything",
                     "/assets/..%2f..%2fapi/secret",
                     "/assets/x%2f..%2f..%2fapi/secret"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.get(path)
            self.assertIn(ctx.exception.code, (400, 401), path)

    def test_root_is_gateway_login_not_upstream(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertNotIn("UPSTREAM-DOCUMENT", body)
        self.assertIn("PIN", body)

    def test_static_asset_is_reachable(self):
        status, body = self.get("/assets/app.js")
        self.assertEqual(status, 200)
        self.assertIn("upstream", body)

    def test_plugin_bundle_query_is_preserved_without_auth(self):
        status, body = self.get(
            "/plugins/??@deepseek-ai/dsh-client-modules/client.js&rev=6cbdf4df4a4b")
        self.assertEqual(status, 200)
        self.assertIn("plugin", body)

    def test_root_icon_is_public(self):
        status, _body = self.get("/favicon.svg")
        self.assertEqual(status, 200)

    def test_unspecified_bind_is_refused(self):
        with open(self.cfg_path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        for host in ("", "*", "0.0.0.0", " 0.0.0.0 ", "::"):
            cfg["instances"][0]["listen"] = {"host": host, "port": free_port()}
            bad = os.path.join(self.tmp.name, "bad-bind.json")
            with open(bad, "w", encoding="utf-8") as f:
                json.dump(cfg, f)
            proc = subprocess.run(["node", GATEWAY, bad], capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 2, host)

    def test_login_then_data_access(self):
        body = urllib.parse.urlencode({"pin": "1234", "i": "local"}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/__login", data=body, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            token = json.loads(r.read().decode()).get("token")
        self.assertTrue(token)
        status, body = self.get("/", headers={"X-DSG-Token": token})
        self.assertEqual(status, 200)
        self.assertIn("UPSTREAM-DOCUMENT", body)
        status, body = self.get("/api/anything", headers={"X-DSG-Token": token})
        self.assertEqual(status, 200)
        self.assertIn("upstream", body)


def shutil_which(name):
    for p in os.environ.get("PATH", "").split(os.pathsep):
        candidate = os.path.join(p, name + (".exe" if os.name == "nt" else ""))
        if os.path.isfile(candidate):
            return candidate
    return None


if __name__ == "__main__":
    unittest.main()
