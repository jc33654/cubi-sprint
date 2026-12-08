"""serve.py against what a page from elsewhere, or another program on this Mac, may send: every
refused request is checked to have run nothing (the probe writes a line per run). No browser is
opened; HOME and CUBI_SPRINT_DIR are temporary folders, so nothing here can reach Jira or the
user's data."""
import io
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, suppress
from pathlib import Path
from unittest import mock

import serve

PROBE = r'''
import os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "ran.log"), "a") as f:
    f.write(sys.argv[1] + "\n")
data = sys.stdin.read()
kind = sys.argv[1]
if kind == "echo":
    sys.stdout.write(data)
elif kind == "argv":
    sys.stdout.write("|".join(sys.argv[2:]))
elif kind == "env":
    sys.stdout.write(os.environ.get("CUBI_BIN", "<none>"))
elif kind in ("big", "bigerr"):
    (sys.stdout if kind == "big" else sys.stderr).write("x" * (5 << 20))
    time.sleep(60)
elif kind == "reveal":
    sys.stdout.write(data + "\n")
'''

COMMANDS = {kind: {"run": ["/usr/bin/python3", "$plugin/probe.py", kind], "args": ["text"], "stdin": 1}
            for kind in ["echo", "env", "big", "bigerr"]}
COMMANDS["argv"] = {"run": ["/usr/bin/python3", "$plugin/probe.py", "argv", "$1"], "args": ["text"]}
COMMANDS["reveal"] = {"run": ["/usr/bin/python3", "$plugin/probe.py", "reveal"], "args": ["text"], "stdin": 1, "reveal": True}


class Running:
    """serve() on a free port, in a thread."""

    def __init__(self, folder, reveal):
        self.server, self.token = serve.serve(folder=folder, reveal=reveal)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def raw(self, head, body=b""):
        """Sends exactly these bytes; the status code (0: closed unanswered) and the whole answer."""
        reply = b""
        with socket.create_connection(("127.0.0.1", self.port), timeout=30) as s:
            with suppress(OSError):   # a refusal may come, and the connection close, before all is sent
                s.sendall((head.encode("latin-1") if isinstance(head, str) else head) + body)
                s.shutdown(socket.SHUT_WR)
            with suppress(ConnectionResetError):
                while chunk := s.recv(65536):
                    reply += chunk
        status = int(reply.split(b" ", 2)[1]) if reply.startswith(b"HTTP/") else 0
        return status, reply

    def post(self, body, headers=None, drop=(), path="/call"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        h = {"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}",
             "X-Sprint-Token": self.token, "Content-Type": "application/json", "Content-Length": str(len(data))}
        h.update(headers or {})
        lines = [f"POST {path} HTTP/1.1"] + [f"{k}: {v}" for k, v in h.items() if k not in drop]
        return self.raw("\r\n".join(lines) + "\r\n\r\n", data)

    def get(self, path, host=None, method="GET"):
        return self.raw(f"{method} {path} HTTP/1.1\r\nHost: {host or f'127.0.0.1:{self.port}'}\r\n\r\n")


def reply_json(reply):
    return json.loads(reply.split(b"\r\n\r\n", 1)[1])


class ServeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "plugin"
        self.folder.mkdir()
        (self.folder / "probe.py").write_text(PROBE)
        (self.folder / "manifest.json").write_text(json.dumps({"commands": COMMANDS}))
        (self.folder / "index.html").write_text("<html><head><title>t</title></head><body><script>var x = 1;</script></body></html>")
        self.revealed = []
        self.env = mock.patch.dict(os.environ, {"HOME": self.tmp.name, "CUBI_SPRINT_DIR": str(Path(self.tmp.name) / "data")})
        self.env.start()
        self.s = Running(self.folder, self.revealed.append)
        self.ok = {"action": "echo", "args": ["hi"]}

    def tearDown(self):
        self.s.server.shutdown()
        self.s.server.server_close()
        self.env.stop()
        self.tmp.cleanup()

    def runs(self):
        log = self.folder / "ran.log"
        return log.read_text().split() if log.exists() else []

    def refused(self, result, codes=range(400, 500)):
        self.assertIn(result[0], codes, result[1][:200])
        self.assertEqual(self.runs(), [])

    # ---- the one way in

    def test_a_call_from_our_page_runs_the_command(self):
        status, reply = self.s.post(self.ok)
        self.assertEqual((status, reply_json(reply)), (200, {"ok": True, "out": "hi", "err": ""}))
        self.assertEqual(self.runs(), ["echo"])

    def test_json_with_a_charset_is_json(self):
        status, _ = self.s.post(self.ok, {"Content-Type": "application/json; charset=utf-8"})
        self.assertEqual((status, self.runs()), (200, ["echo"]))

    def test_only_loopback_is_listened_on(self):
        self.assertEqual(self.s.server.server_address[0], "127.0.0.1")

    # ---- whose request

    def test_another_host_is_refused(self):
        port = self.s.port
        for host in [f"localhost:{port}", "127.0.0.1", f"LOCALHOST:{port}", f"127.0.0.1:{port + 1}", f"evil.example:{port}", ""]:
            with self.subTest(host=host):
                self.refused(self.s.post(self.ok, {"Host": host}), [403])
        self.refused(self.s.post(self.ok, drop=("Host",)), [403])

    def test_two_hosts_or_an_absolute_target_are_refused(self):
        self.refused(self.s.raw(f"POST /call HTTP/1.1\r\nHost: 127.0.0.1:{self.s.port}\r\nHost: 127.0.0.1:{self.s.port}\r\n\r\n"), [403])
        self.refused(self.s.post(self.ok, path="http://evil/call"), [403])
        self.refused(self.s.post(self.ok, path=f"http://127.0.0.1:{self.s.port}/call"), [403])

    def test_another_origin_is_refused(self):
        port = self.s.port
        for origin in ["null", f"http://127.0.0.1:{port}/", f"http://127.0.0.1:{port + 1}", f"http://localhost:{port}",
                       f"https://127.0.0.1:{port}", "http://evil.example"]:
            with self.subTest(origin=origin):
                self.refused(self.s.post(self.ok, {"Origin": origin}), [403])
        self.refused(self.s.post(self.ok, drop=("Origin",)), [403])

    def test_a_wrong_token_is_refused_without_breaking(self):
        for token in ["", "x", self.s.token + "x", self.s.token[:-1], "a" * 10000]:
            with self.subTest(token=token[:20]):
                self.refused(self.s.post(self.ok, {"X-Sprint-Token": token}), [403])
        self.refused(self.s.post(self.ok, drop=("X-Sprint-Token",)), [403])
        head = (f"POST /call HTTP/1.1\r\nHost: 127.0.0.1:{self.s.port}\r\nOrigin: http://127.0.0.1:{self.s.port}\r\n"
                f"Content-Type: application/json\r\nContent-Length: 2\r\nX-Sprint-Token: ").encode() + "權杖é".encode() + b"\r\n\r\n"
        self.refused(self.s.raw(head, b"{}"), [403])
        twice = f"{self.s.token}\r\nX-Sprint-Token: {self.s.token}"
        self.refused(self.s.post(self.ok, {"X-Sprint-Token": twice}), [403])

    # ---- what the request is

    def test_a_form_a_page_may_send_anywhere_is_refused(self):
        for kind in ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"]:
            with self.subTest(kind=kind):
                self.refused(self.s.post(self.ok, {"Content-Type": kind}), [415])
        self.refused(self.s.post(self.ok, drop=("Content-Type",)), [415])

    def test_a_body_without_a_sound_length_is_refused(self):
        self.refused(self.s.post(self.ok, drop=("Content-Length",)), [411])
        self.refused(self.s.post(self.ok, {"Content-Length": "-1"}), [411])
        self.refused(self.s.post(self.ok, {"Transfer-Encoding": "chunked"}, drop=("Content-Length",)), [411])
        self.refused(self.s.post(self.ok, {"Transfer-Encoding": "chunked"}), [411])
        self.refused(self.s.post(b"", {"Content-Length": str(10 << 30)}), [413])
        # Digits to str.isdigit() but not to int() or not plain: "²" (Latin-1), "١" (sent as its UTF-8 bytes).
        for odd in ["²", "1²", "١".encode().decode("latin-1"), "+1", "0x10", "1e3", "1_0"]:
            with self.subTest(length=odd):
                self.refused(self.s.post(self.ok, {"Content-Length": odd}), [411])

    def test_what_is_not_a_call_is_refused(self):
        deep = b"[" * 100000 + b"]" * 100000
        for body in [b"{", b"[]", b'"x"', deep, b"\xff\xfe", {"action": "echo"}, {"action": "echo", "args": "hi"},
                     {"action": "echo", "args": [1]}, {"action": "echo", "args": []}, {"action": "echo", "args": ["a", "b"]},
                     {"action": "nope", "args": ["x"]}, {"action": "session.new", "args": ["{}"]}, {"action": 1, "args": ["x"]},
                     b'{"action": "echo", "args": ["\\ud800"]}', b'{"action": "echo", "args": ["x"], "n": ' + b"9" * 100000 + b"}",
                     b'{"action": "echo", "args": ["x"], "n": 1.' + b"5" * 100000 + b"}"]:
            with self.subTest(body=str(body)[:40]):
                self.refused(self.s.post(body))
        self.refused(self.s.post(self.ok, path="/other"), [404])

    def test_the_text_limit_counts_utf8_bytes_as_cubi_does(self):
        self.refused(self.s.post({"action": "echo", "args": ["中" * (serve.TEXT_LIMIT // 3 + 1)]}), [400])
        status, reply = self.s.post({"action": "echo", "args": ["中" * (serve.TEXT_LIMIT // 3)]})
        self.assertEqual((status, reply_json(reply)["ok"], self.runs()), (200, True, ["echo"]))

    # ---- how it runs

    def test_no_shell_and_no_cubi_bin(self):
        with mock.patch.dict(os.environ, {"CUBI_BIN": "/Applications/Cubi.app/Contents/MacOS/cubi"}):
            _, env = self.s.post({"action": "env", "args": ["{}"]})
        self.assertEqual(reply_json(env)["out"], "<none>")
        _, argv = self.s.post({"action": "argv", "args": ["a; touch pwned $(id)"]})
        self.assertEqual(reply_json(argv)["out"], "a; touch pwned $(id)")
        self.assertFalse((self.folder / "pwned").exists())

    def test_output_past_the_limit_kills_the_command(self):
        for action in ["big", "bigerr"]:
            with self.subTest(action=action):
                started = time.monotonic()
                status, reply = self.s.post({"action": action, "args": ["{}"]})
                self.assertLess(time.monotonic() - started, 20)   # the probe sleeps 60 s after writing
                self.assertEqual((status, reply_json(reply)["ok"]), (200, False))
                self.assertIn("超過", reply_json(reply)["err"])

    def test_reveal_shows_only_an_absolute_path_to_a_file(self):
        real = self.folder / "export.md"
        real.write_text("x")
        for path, shown in [(str(real), True), ("export.md", False), ("-R", False), ("--help", False),
                            (str(self.folder), False), (str(self.folder / "missing.md"), False), ("", False)]:
            with self.subTest(path=path):
                self.revealed.clear()
                _, reply = self.s.post({"action": "reveal", "args": [path]})
                self.assertEqual((reply_json(reply)["ok"], self.revealed), (shown, [path] if shown else []))

    # ---- what is served

    def test_only_the_page_its_two_scripts_and_ping_are_served(self):
        for path in ["/", "/bridge.js", "/cubi-kit.js"]:
            with self.subTest(path=path):
                self.assertEqual(self.s.get(path)[0], 200)
        self.assertEqual(self.s.get("/ping")[0], 204)
        for path in ["/ping?x", "//ping"]:
            with self.subTest(path=path):
                self.assertEqual(self.s.get(path)[0], 404)
        self.assertEqual(self.s.get("/ping", method="HEAD")[0], 501)
        self.assertEqual(self.s.post(self.ok, path="/ping")[0], 404)
        self.assertEqual(self.s.get("/ping", host=f"localhost:{self.s.port}")[0], 403)
        self.assertEqual(self.s.get("/ping", host=f"127.0.0.1:{self.s.port + 1}")[0], 403)
        for path in ["/?x", "/index.html", "/bridge.js?x", "//bridge.js", "/%2e%2e/serve.py", "/..%2fserve.py",
                     "/..\\serve.py", "/probe.py", "/manifest.json", "/serve.py", "/tests/test_serve.py", "*"]:
            with self.subTest(path=path):
                status, reply = self.s.get(path)
                self.assertIn(status, [403, 404])
                self.assertNotIn(b"ran.log", reply)
        for method in ["HEAD", "OPTIONS", "PUT", "DELETE"]:
            with self.subTest(method=method):
                status, reply = self.s.get("/probe.py", method=method)
                self.assertGreaterEqual(status, 400)
                self.assertNotIn(b"ran.log", reply)
        self.assertEqual(self.s.get("/", host=f"localhost:{self.s.port}")[0], 403)

    def test_ping_says_only_that_the_server_is_there(self):
        status, reply = self.s.raw(f"GET /ping HTTP/1.1\r\nHost: 127.0.0.1:{self.s.port}\r\nOrigin: https://evil.example\r\n\r\n")
        head, body = reply.split(b"\r\n\r\n", 1)
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")
        self.assertIn(b"Cache-Control: no-store", head.split(b"\r\n"))
        self.assertNotIn(b"access-control-allow-origin", head.lower())
        self.assertEqual(self.runs(), [])

    def test_every_page_has_its_own_nonce_on_its_one_script(self):
        pages = [self.s.get("/")[1] for _ in range(2)]
        nonces = []
        for reply in pages:
            head, body = reply.split(b"\r\n\r\n", 1)
            csp = [line for line in head.split(b"\r\n") if line.lower().startswith(b"content-security-policy:")][0].decode()
            nonce = csp.split("'nonce-")[1].split("'")[0]
            nonces.append(nonce)
            self.assertIn(f'<script nonce="{nonce}">'.encode(), body)
            self.assertIn(b"default-src 'none'", head)
            self.assertEqual(body.count(b"<script"), 3)   # the kit, the bridge (same origin) and the page's own
            self.assertLess(body.index(b'src="/cubi-kit.js"'), body.index(b"<title>"))
        self.assertNotEqual(nonces[0], nonces[1])

    def test_a_connection_that_stops_sending_is_dropped(self):
        self.s.server.shutdown()
        self.s.server.server_close()
        with mock.patch.object(serve, "IDLE_TIMEOUT", 1):
            self.s = Running(self.folder, self.revealed.append)
        port = self.s.port
        half_head = b"GET / HTTP/1.1\r\n"
        short_body = (f"POST /call HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n"
                      f"X-Sprint-Token: {self.s.token}\r\nContent-Type: application/json\r\nContent-Length: 100\r\n\r\n").encode() + b'{"action"'
        for sent in [b"", half_head, short_body]:
            with self.subTest(sent=sent[:20]):
                with socket.create_connection(("127.0.0.1", port), timeout=10) as s:
                    s.sendall(sent)
                    started = time.monotonic()
                    self.assertEqual(s.recv(65536), b"")   # closed by the server, unanswered
                    self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.runs(), [])

    def test_the_token_is_never_logged(self):
        log = io.StringIO()
        with redirect_stderr(log):
            self.s.post(self.ok)
            self.s.post(self.ok, {"Origin": "null"})
            self.s.get("/missing")
        self.assertNotIn(self.s.token, log.getvalue())


class RealPanelTests(unittest.TestCase):
    """The real manifest and sprint.py, on test data only."""

    def test_panel_state_answers_through_the_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"HOME": tmp, "CUBI_SPRINT_DIR": os.path.join(tmp, "data")}):
                s = Running(serve.HERE, lambda path: self.fail("nothing to reveal"))
                try:
                    status, reply = s.post({"action": "panel.state", "args": ["{}"]})
                finally:
                    s.server.shutdown()
                    s.server.server_close()
            answer = reply_json(reply)
            self.assertEqual((status, answer["ok"]), (200, True), answer["err"])
            self.assertIn("config", json.loads(answer["out"]))
            self.assertTrue(os.path.exists(os.path.join(tmp, "data", "config.json")))


if __name__ == "__main__":
    unittest.main()
