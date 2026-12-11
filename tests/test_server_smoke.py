"""Starts the real server in an empty folder - what a fresh `git clone` looks like - and calls it."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FreshStartTests(unittest.TestCase):
    def test_server_starts_empty_and_serves_api(self):
        with tempfile.TemporaryDirectory() as d:
            port = free_port()
            env = dict(os.environ, DATA_DIR=d, PORT=str(port), APIFY_TOKENS="")
            p = subprocess.Popen([sys.executable, os.path.join(ROOT, "server.py")], env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=d)
            base = "http://127.0.0.1:%d" % port
            try:
                for _ in range(80):
                    try:
                        state = json.load(urllib.request.urlopen(base + "/api/state"))
                        break
                    except Exception:
                        if p.poll() is not None:
                            self.fail("server exited: " + p.stdout.read().decode())
                        time.sleep(0.1)
                else:
                    self.fail("server did not start")
                self.assertEqual(state["stats"]["total"], 0)
                self.assertIn(b"Leads Harvester", urllib.request.urlopen(base + "/").read())
                leads = json.load(urllib.request.urlopen(base + "/api/leads"))
                self.assertEqual((leads["total"], leads["rows"]), (0, []))
                csv = urllib.request.urlopen(base + "/api/export?format=csv").read()
                self.assertTrue(csv.startswith(b"\xef\xbb\xbf"))
                self.assertTrue(os.path.exists(os.path.join(d, "leads.db")))
            finally:
                p.terminate()
                p.communicate(timeout=10)


if __name__ == "__main__":
    unittest.main()
