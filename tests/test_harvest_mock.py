"""Full harvest through the real HTTP API against a local fake Apify.

Proves: a fresh clone + a tokens file (even one saved as UTF-16 by Windows PowerShell) -> Harvest works,
skips a token with no credit left, stores leads in SQLite, and never stores the same lead twice.
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
USED = []          # token of every /search call
COUNTER = [0]


class FakeApify(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def token(self):
        return (self.headers.get("Authorization") or "").replace("Bearer ", "")

    def do_GET(self):
        if self.path.startswith("/v2/users/me/limits"):
            spent = 5.0 if self.token() == "tok_empty" else 1.0     # limit is 5.0 USD
            return self.reply({"data": {"current": {"monthlyUsageUsd": spent}, "limits": {"maxMonthlyUsageUsd": 5.0}}})
        if self.path.startswith("/v2/users/me"):
            return self.reply({"data": {"id": "acct_" + self.token(), "username": "u"}})
        self.reply({"error": {"message": "not found"}}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path == "/search":
            USED.append(self.token())
            if self.token() == "tok_empty":      # what Apify answers when a key's credit is finished
                return self.reply({"error": {"message": "Monthly usage hard limit exceeded"}}, 402)
            out = []
            for _ in range(int(body.get("pageSize", 10))):
                COUNTER[0] += 1
                out.append({"firstName": "T", "email": "lead%d@example.com" % COUNTER[0],
                            "emailStatus": "deliverable", "companyName": "Co", "companySize": 5})
            return self.reply({"results": out})
        self.reply({"error": {"message": "not found"}}, 404)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class HarvestTests(unittest.TestCase):
    def test_harvest_with_added_keys(self):
        fake = ThreadingHTTPServer(("127.0.0.1", free_port()), FakeApify)
        threading.Thread(target=fake.serve_forever, daemon=True).start()
        fake_url = "http://127.0.0.1:%d" % fake.server_address[1]
        with tempfile.TemporaryDirectory() as d:
            tokens = os.path.join(d, "tokens.txt")
            with open(tokens, "wb") as f:   # PowerShell `>` writes UTF-16 with a BOM: must still work
                f.write("# my keys\ntok_empty\ntok_good\n".encode("utf-16"))
            port = free_port()
            env = dict(os.environ, DATA_DIR=d, PORT=str(port), TOKENS_FILE=tokens, APIFY_TOKENS="",
                       APIFY_API_BASE=fake_url + "/v2", APIFY_SEARCH_URL=fake_url)
            p = subprocess.Popen([sys.executable, os.path.join(ROOT, "server.py")], env=env, cwd=d,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            base = "http://127.0.0.1:%d" % port

            def call(path, body=None):
                req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                             method="GET" if body is None else "POST")
                return json.load(urllib.request.urlopen(req, timeout=20))
            try:
                for _ in range(80):
                    try:
                        st = call("/api/state")
                        break
                    except Exception:
                        if p.poll() is not None:
                            self.fail("server exited: " + p.stdout.read().decode())
                        time.sleep(0.1)
                else:
                    self.fail("server did not start")
                self.assertEqual((st["cfg"]["hasToken"], st["cfg"]["keyCount"]), (True, 2))
                call("/api/config", {"cap": 120, "autoDedupe": True, "dedupeKey": "__auto"})
                call("/api/harvest", {})
                for _ in range(150):
                    st = call("/api/state")
                    if not st["run"]["busy"] and st["run"]["lastResult"]:
                        break
                    time.sleep(0.2)
                self.assertTrue(st["run"]["lastResult"]["ok"], st["run"]["lastResult"])
                self.assertEqual(st["stats"]["total"], 120)
                self.assertEqual(USED[0], "tok_empty")                 # tried first...
                self.assertEqual(set(USED[1:]), {"tok_good"})          # ...then rotated to the key with credit
                rows = call("/api/leads?limit=1000")["rows"]
                self.assertEqual(len({r["email"] for r in rows}), 120)
            finally:
                p.terminate()
                p.communicate(timeout=10)
                fake.shutdown()


if __name__ == "__main__":
    unittest.main()
