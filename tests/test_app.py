"""The Sprint app's side of the server (bin/sprint-app, serve.py --owner): started in the
background, the address handed back on a pipe, one server per data folder, and gone when the app
is. The app here is a stand-in process (/bin/sleep): what the server watches is a pid. HOME and the
data folder are temporary; Jira is never reached (no netrc there)."""
import http.client
import os
import re
import signal
import subprocess
import tempfile
import time
import unittest
from urllib.parse import urlsplit

import sprint  # noqa: F401 — first: the modules import each other in this order
import serve
import store
import ticker

LAUNCHER = serve.HERE / "bin" / "sprint-app"
# A server's tick, from this working tree (manifest.json's "tick"), as pgrep -f sees it.
TICK = re.escape(str(serve.HERE / "sprint.py")) + " tick$"


def gone(pid, seconds=5):
    """True once process `pid` has ended (it is not a child of the test: sprint-app was its parent)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def none_run(pattern, seconds=30):
    """Returns once no process's arguments match `pattern` (pgrep -f); an AssertionError naming them
    past `seconds`. A server's tick (sprint.py tick) runs in a session of its own and outlives the
    server, writing Python's bytecode cache into HOME (~/Library/Caches/com.apple.python): a test's
    temporary HOME is removed only once none runs. The error lists each one's pid and command line
    (pgrep -fl), so a CI log says what was still running, not only its pid."""
    end = time.monotonic() + seconds
    while True:
        left = subprocess.run(["/usr/bin/pgrep", "-fl", pattern], capture_output=True, text=True).stdout.splitlines()
        if not left:
            return
        if time.monotonic() > end:
            raise AssertionError(f"{seconds} 秒後還在跑：{'；'.join(left)}")
        time.sleep(0.05)


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # Cleanups run after tearDown even when it fails (a server that did not go), last added first:
        # no tick left, then the temporary HOME removed.
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(none_run, TICK)
        self.env = dict(os.environ, HOME=self.tmp.name, CUBI_SPRINT_DIR=os.path.join(self.tmp.name, "data"))
        self.owner = subprocess.Popen(["/bin/sleep", "60"])
        self.servers = []

    def tearDown(self):
        for pid in self.servers:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.owner.kill()
        self.owner.wait()
        for pid in self.servers:
            self.assertTrue(gone(pid), pid)

    def launch(self, owner):
        p = subprocess.run(["/usr/bin/python3", "-I", str(LAUNCHER), str(owner)], env=self.env,
                           capture_output=True, text=True, timeout=30)
        if p.returncode == 0:
            self.servers.append(int(p.stdout.split("\n")[0]))
        return p

    def started(self):
        p = self.launch(self.owner.pid)
        self.assertEqual(p.returncode, 0, p.stderr)
        pid, url = p.stdout.split("\n")[:2]
        return int(pid), url

    def test_hands_back_the_server_and_its_address_and_the_panel_answers(self):
        pid, url = self.started()
        parts = urlsplit(url)
        self.assertEqual((parts.scheme, parts.hostname, parts.path), ("http", "127.0.0.1", "/"))
        self.assertRegex(parts.fragment, r"^t=[A-Za-z0-9_-]{43}$")
        conn = http.client.HTTPConnection("127.0.0.1", parts.port, timeout=5)
        conn.request("GET", "/", headers={"Host": parts.netloc})
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()
        # The token is in no command line: ps shows the server's arguments to every user.
        command = subprocess.run(["/bin/ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
        self.assertIn(f"--owner {self.owner.pid}", command)
        self.assertNotIn(parts.fragment[2:], command)

    def test_the_server_ends_when_the_app_is_killed(self):
        pid, _ = self.started()
        self.assertFalse(gone(pid, 0.5))
        self.owner.send_signal(signal.SIGKILL)
        self.assertTrue(gone(pid))

    def test_the_server_ends_when_the_app_quits(self):
        self.owner.kill()
        self.owner.wait()
        self.owner = subprocess.Popen(["/bin/sleep", "3"])   # long enough for a slow start
        pid, _ = self.started()
        self.owner.wait()   # exits on its own, status 0
        self.assertEqual(self.owner.returncode, 0)
        self.assertTrue(gone(pid))

    def test_an_owner_of_another_user_or_gone_is_refused(self):
        p = self.launch(1)   # launchd, root's
        self.assertEqual(p.returncode, 1)
        self.assertIn("--owner：1 不是這個使用者的行程", p.stderr)
        ended = subprocess.Popen(["/usr/bin/true"])
        ended.wait()
        p = self.launch(ended.pid)
        self.assertEqual(p.returncode, 1)
        self.assertIn(f"--owner：{ended.pid} 已經結束了", p.stderr)

    def test_one_server_per_data_folder(self):
        pid, _ = self.started()
        p = self.launch(self.owner.pid)
        self.assertEqual(p.returncode, 1)
        self.assertIn("sprint 面板已經開著了", p.stderr)
        self.assertFalse(gone(pid, 0.2))
        os.kill(pid, signal.SIGKILL)
        self.assertTrue(gone(pid))
        self.started()   # the lock went with the process

    def test_bad_arguments(self):
        for args in ([], ["0"], ["12a"], ["1", "2"]):
            p = subprocess.run(["/usr/bin/python3", "-I", str(LAUNCHER), *args], env=self.env, capture_output=True, text=True, timeout=30)
            self.assertEqual(p.returncode, 64, args)

    def test_the_server_reads_the_data_folder_sprint_writes(self):
        self.assertEqual(ticker.DATA_DIR, store.DEFAULT_DIR)


if __name__ == "__main__":
    unittest.main()
