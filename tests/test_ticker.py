"""The browser version's minute tick (ticker.py): one at a time, never while Cubi runs, a bad
minute said once and the next one still coming. The real tick runs on test data only, with HOME
a temporary folder: no netrc there, so Jira is never reached (jira.py asks for the account,
line 38, before it opens a connection, line 41)."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import sprint  # noqa: F401 — first, as sprint.py is in use: the modules import each other in this order
import autopush
import serve
import ticker
from store import Store
from tests.test_app import TICK, none_run


def wait_until(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not check():
        time.sleep(0.01)
    return check()


class TickerTests(unittest.TestCase):
    def test_cubi_is_looked_for_among_this_users_processes_by_its_exact_name(self):
        with mock.patch("subprocess.run") as run:
            run.return_value.returncode = 1
            self.assertFalse(ticker.cubi_running())
        self.assertEqual(run.call_args.args[0], ["/usr/bin/pgrep", "-U", str(os.getuid()), "-x", "cubi"])

    def test_no_tick_while_cubi_runs(self):
        ran = []
        self.assertEqual(ticker.tick_once(lambda arg: ran.append(arg), cubi=lambda: True), "cubi")
        self.assertEqual(ran, [])
        self.assertEqual(ticker.tick_once(lambda arg: ran.append(arg) or {"ok": True}, cubi=lambda: False), "ok")
        self.assertEqual(ran, ['{"sessions": []}'])
        self.assertEqual(ticker.tick_once(lambda arg: {"ok": False, "err": "x"}, cubi=lambda: False), "failed")

    def test_one_tick_at_a_time_and_none_after_stop(self):
        active, most, count = [0], [0], [0]
        lock = threading.Lock()

        def slow(arg):
            with lock:
                active[0] += 1
                most[0] = max(most[0], active[0])
            time.sleep(0.05)   # longer than `every`
            with lock:
                active[0] -= 1
                count[0] += 1
            return {"ok": True}
        stop = ticker.start(slow, 0.001, cubi=lambda: False, log=lambda line: None)
        self.assertTrue(wait_until(lambda: count[0] >= 4))
        stop.set()
        time.sleep(0.1)
        settled = count[0]
        time.sleep(0.2)
        self.assertEqual((most[0], count[0]), (1, settled))

    def test_a_bad_minute_is_said_once_and_the_ticks_go_on(self):
        log, calls = [], [0]

        def flaky(arg):
            calls[0] += 1
            if calls[0] <= 3:
                raise RuntimeError("token-like-secret")
            return {"ok": calls[0] % 2 == 0, "err": "x"}
        stop = ticker.start(flaky, 0.001, cubi=lambda: False, log=log.append)
        self.assertTrue(wait_until(lambda: calls[0] >= 8))
        stop.set()
        self.assertEqual(log[0], "sprint 的例行工作出錯：crashed (RuntimeError)，下一分鐘再試")
        self.assertEqual(log.count(log[0]), 1)   # three crashes in a row: said once
        self.assertIn("sprint 的例行工作這一分鐘失敗了，下一分鐘再試", log)
        self.assertFalse(any("token-like-secret" in line for line in log))

    def test_while_cubi_runs_that_is_said_once(self):
        log, looks = [], [0]

        def cubi():
            looks[0] += 1
            return True
        stop = ticker.start(lambda arg: self.fail("ticked while cubi runs"), 0.001, cubi=cubi, log=log.append)
        self.assertTrue(wait_until(lambda: looks[0] >= 5))
        stop.set()
        self.assertEqual(log, ["sprint 的例行工作交給 Cubi（Cubi 在跑；Cubi 裡的 sprint 要開著）"])


class StartTests(unittest.TestCase):
    def test_serve_starts_as_a_user_runs_it(self):
        """/usr/bin/python3 -I serve.py from anywhere: its own modules (ticker) still found."""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp, CUBI_SPRINT_DIR=os.path.join(tmp, "data"))
            p = subprocess.Popen(["/usr/bin/python3", "-I", str(serve.HERE / "serve.py"), "--no-open", "--no-tick"], cwd=tmp, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                first = p.stdout.readline()
            finally:
                p.kill()
                p.communicate()
            self.assertTrue(first.startswith("sprint 面板：http://127.0.0.1:"), first)

    def test_serve_starts_with_its_tick(self):
        """As a user runs it, tick and all: the first tick (Cubi running or not) leaves it serving."""
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp, CUBI_SPRINT_DIR=os.path.join(tmp, "data"))
            p = subprocess.Popen(["/usr/bin/python3", "-I", str(serve.HERE / "serve.py"), "--no-open"], cwd=tmp, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                first = p.stdout.readline()
                # A tick opens the store, which makes its lock file (the server's own is .serve.lock).
                ticked = wait_until(lambda: os.path.exists(os.path.join(tmp, "data", ".lock")) or ticker.cubi_running())
                time.sleep(0.5)
                alive = p.poll() is None
            finally:
                p.kill()
                p.communicate()
                none_run(TICK)
            self.assertTrue(first.startswith("sprint 面板：http://127.0.0.1:"), first)
            self.assertTrue(ticked)
            self.assertTrue(alive)


class RealTickTests(unittest.TestCase):
    def test_the_real_tick_runs_on_test_data_and_never_reaches_jira(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = os.path.join(tmp, "data")
            store = Store(data)
            store.config.update(site="jira.example", autoPushHours=True, actualHoursField="customfield_10099")
            store.new_sprint("Sprint1", "", "2026-11-23", "2026-12-06")
            store.add_to_sprint("Sprint1", "PROJ-1")
            store.ticket("PROJ-1").update(summary="示範")
            autopush.queue(store, ["PROJ-1"])
            store.save()
            store.close()
            with mock.patch.dict(os.environ, {"HOME": tmp, "CUBI_SPRINT_DIR": data}):
                commands = serve.load_commands(serve.HERE)
                outcome = ticker.tick_once(lambda arg: serve.run(commands["tick"], [arg], serve.HERE), cubi=lambda: False)
            self.assertEqual(outcome, "ok")
            with open(os.path.join(data, "tickets.json"), encoding="utf-8") as f:
                mark = json.load(f)["PROJ-1"]["hoursPush"]
            # Asked for the account, found no netrc in the test HOME, and so never connected.
            self.assertIn(f"讀不到 {tmp}/.config/atlassian/netrc", mark["error"])
            self.assertTrue(mark["pending"])


if __name__ == "__main__":
    unittest.main()
