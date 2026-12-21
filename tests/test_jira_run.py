"""/jira on one ticket (jira_run.py): an ordinary session in the folder set in 設定, first line
"/jira KEY" and nothing else from the ticket. The browser version's line is run once through /bin/sh,
with a stand-in claude, to show the folder and the line reach it as they are."""
import io
import json
import os
import shlex
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sprint  # first, as sprint.py is in use: the modules import each other in this order
import common
from jira_run import jira_brief
from panel import config_set
from store import Store


class JiraRunTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.code = os.path.join(self.dir.name, "repo")
        os.makedirs(self.code)
        self.store = Store(os.path.join(self.dir.name, "data"))
        self.store.config.update(projectKey="PROJ", site="jira.example", jiraSessionDir=self.code)
        self.store.new_sprint("Sprint7", "", "2026-11-16", "2026-11-29")
        self.store.add_to_sprint("Sprint7", "PROJ-1")
        self.store.ticket("PROJ-1").update(summary="標題 SUMMARY-TEXT", notes="筆記 NOTES-TEXT", description="描述 DESC-TEXT")
        # Jira is never asked: a call would fail the test.
        self.real = common.jira
        common.jira = lambda store: self.fail("jira.brief must not ask Jira")

    def tearDown(self):
        common.jira = self.real
        self.store.close()
        self.dir.cleanup()

    def test_the_first_line_is_jira_and_the_key_alone(self):
        with mock.patch.dict(os.environ, {"SPRINT_HOST": ""}):
            out = jira_brief(self.store, {"key": "PROJ-1"})
        self.assertEqual(out, {"directory": self.code, "prompt": "/jira PROJ-1"})

    def test_nothing_about_the_ticket_goes_with_it(self):
        with mock.patch.dict(os.environ, {"SPRINT_HOST": "browser"}):
            out = jira_brief(self.store, {"key": "PROJ-1"})
        said = json.dumps(out, ensure_ascii=False)
        for text in ("SUMMARY-TEXT", "NOTES-TEXT", "DESC-TEXT", "jira.example"):
            self.assertNotIn(text, said)

    def test_a_key_not_in_the_exact_form_or_not_held_is_refused(self):
        for key in ("proj-1", "PROJ-1 ", "PROJ-1; rm -rf ~", "PROJ-1\n", "$(x)", None, 1, "PROJ-404"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                jira_brief(self.store, {"key": key})

    def test_no_folder_set_says_where_to_set_it(self):
        for empty in ("", "   ", None):
            self.store.config["jiraSessionDir"] = empty
            with self.subTest(value=empty), self.assertRaises(ValueError) as e:
                jira_brief(self.store, {"key": "PROJ-1"})
            self.assertEqual(str(e.exception), "先在設定頁填 /jira 要開在哪個資料夾（設定分頁「執行 /jira」）")

    def test_a_folder_that_is_not_there_or_is_home_is_refused(self):
        for folder, says in ((os.path.join(self.dir.name, "gone"), "不存在"), ("~", "家目錄")):
            self.store.config["jiraSessionDir"] = folder
            with self.subTest(folder=folder), self.assertRaises(ValueError) as e:
                jira_brief(self.store, {"key": "PROJ-1"})
            self.assertIn(says, str(e.exception))

    def test_settings_check_the_folder_and_keep_empty(self):
        config_set(self.store, {"jiraSessionDir": ""})
        self.assertEqual(self.store.config["jiraSessionDir"], "")
        with self.assertRaises(ValueError):
            config_set(self.store, {"jiraSessionDir": os.path.join(self.dir.name, "gone")})
        self.assertEqual(self.store.config["jiraSessionDir"], "")
        config_set(self.store, {"jiraSessionDir": self.code})
        self.assertEqual(self.store.config["jiraSessionDir"], self.code)

    def test_browser_line_is_cubis_line_with_no_flags(self):
        with mock.patch.dict(os.environ, {"SPRINT_HOST": "browser"}):
            out = jira_brief(self.store, {"key": "PROJ-1"})
        self.assertEqual(shlex.split(out["command"]), ["cd", self.code, "&&", "claude", "--", "/jira PROJ-1"])
        for flag in ("--restricted", "--permission-mode", "--disable-slash-commands", "--settings", "--tools", "--allowedTools"):
            self.assertNotIn(flag, out["command"])

    def test_a_folder_under_home_written_with_a_tilde_is_made_absolute(self):
        """Inside single quotes sh does not expand ~: `cd '~/proj'` would fail in the browser version."""
        home = os.path.join(self.dir.name, "home")
        os.makedirs(os.path.join(home, "proj"))
        self.store.config["jiraSessionDir"] = "~/proj"
        with mock.patch.dict(os.environ, {"HOME": home, "SPRINT_HOST": "browser"}):
            out = jira_brief(self.store, {"key": "PROJ-1"})
        self.assertEqual(out["directory"], os.path.join(home, "proj"))
        self.assertEqual(shlex.split(out["command"])[:2], ["cd", os.path.join(home, "proj")])
        self.assertNotIn("~", out["command"])

    def test_a_folder_with_quotes_and_dollar_paren_runs_as_written(self):
        odd = os.path.join(self.dir.name, "my 'repo' $(touch PWNED) `touch PWNED2` $HOME")
        os.makedirs(odd)
        self.store.config["jiraSessionDir"] = odd
        with mock.patch.dict(os.environ, {"SPRINT_HOST": "browser"}):
            out = jira_brief(self.store, {"key": "PROJ-1"})
        self.assertEqual(shlex.split(out["command"]), ["cd", odd, "&&", "claude", "--", "/jira PROJ-1"])
        # A stand-in claude records where it ran and what it got; nothing else may happen.
        bin_dir = os.path.join(self.dir.name, "bin")
        os.makedirs(bin_dir)
        log = os.path.join(self.dir.name, "claude.json")
        stub = os.path.join(bin_dir, "claude")
        with open(stub, "w") as f:
            f.write(f"#!/usr/bin/python3 -I\nimport json, os, sys\njson.dump({{'cwd': os.getcwd(), 'argv': sys.argv[1:]}}, open({log!r}, 'w'))\n")
        os.chmod(stub, stat.S_IRWXU)
        run = subprocess.run(["/bin/sh", "-c", out["command"]], cwd=self.dir.name, capture_output=True, text=True,
                             env={"PATH": bin_dir + ":/usr/bin:/bin", "HOME": self.dir.name}, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        with open(log) as f:
            got = json.load(f)
        self.assertEqual(os.path.realpath(got["cwd"]), os.path.realpath(odd))
        self.assertEqual(got["argv"], ["--", "/jira PROJ-1"])
        for left in ("PWNED", "PWNED2"):
            self.assertFalse(os.path.exists(os.path.join(self.dir.name, left)))
            self.assertFalse(os.path.exists(os.path.join(self.dir.name, "data", left)))

    def test_it_writes_nothing(self):
        """Not even a default that loading fills in (here estimateRules, taken out of config.json)."""
        self.store.save()
        data = Path(self.store.root)
        config = json.loads((data / "config.json").read_text(encoding="utf-8"))
        del config["estimateRules"]
        (data / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
        files = lambda: {f.name: f.read_bytes() for f in data.glob("*.json")}
        before = files()
        self.store.close()
        with mock.patch.dict(os.environ, {"CUBI_SPRINT_DIR": str(data), "SPRINT_HOST": ""}), \
                mock.patch("sys.stdin", io.StringIO(json.dumps({"key": "PROJ-1"}))), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            sprint.main(["sprint.py", "jira.brief"])
        self.assertEqual(json.loads(stdout.getvalue()), {"directory": self.code, "prompt": "/jira PROJ-1"})
        self.assertEqual(files(), before)
        self.store = Store(str(data))


if __name__ == "__main__":
    unittest.main()
