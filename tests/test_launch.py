"""The browser version's restricted session (launch.py) and its handback script (bin/sprint-handback).
The deny-rule, settings and allow-rule cases are Cubi's own test vectors (SessionNewSpecTests,
SessionLaunchTests), so the two stay the same. HOME is a temporary folder throughout."""
import importlib.machinery
import importlib.util
import io
import json
import os
import shlex
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import sprint  # first, as sprint.py is in use: the modules import each other in this order
import common
import handback
import launch
from store import Store

HERE = Path(__file__).resolve().parent.parent


def load_handback():
    loader = importlib.machinery.SourceFileLoader("sprint_handback", str(HERE / "bin" / "sprint-handback"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class RulesTests(unittest.TestCase):
    def test_deny_rules_anchored_to_their_file_mean_the_same_elsewhere(self):
        def deny(rules):
            return {"permissions": {"deny": rules}}
        proj = "/Users/me/My Proj 專案"
        settings = launch.restricted_settings([
            (deny(["Read(/notes/**)", "Read(**/.env)", "Read(~/.ssh/**)", "Read(//etc/passwd)", "Bash(/usr/bin/curl:*)"]), "~/.claude"),
            (deny(["Read(/secrets/**)", "Edit(/config/prod.yml)", "Read(./local/**)", "Read(build/**)", "WebFetch(domain:example.com)"]), "/" + proj),
            (deny(["Write(/x)", "Grep(/logs/**)", "Read(/secrets/**)", "mcp__server__tool"]), "/" + proj),
        ])
        self.assertEqual(settings["permissions"]["deny"], [
            "Read(~/.claude/notes/**)", "Read(**/.env)", "Read(~/.ssh/**)", "Read(//etc/passwd)", "Bash(/usr/bin/curl:*)",
            f"Read(/{proj}/secrets/**)", f"Edit(/{proj}/config/prod.yml)", "Read(./local/**)", "Read(build/**)", "WebFetch(domain:example.com)",
            f"Write(/{proj}/x)", f"Grep(/{proj}/logs/**)", "mcp__server__tool"])
        for tool in launch.PATH_TOOLS:
            self.assertEqual(launch.portable_deny_rule(f"{tool}(/a/b)", "//w"), f"{tool}(//w/a/b)")
            self.assertEqual(launch.portable_deny_rule(f"{tool}(//a/b)", "//w"), f"{tool}(//a/b)")
        for same in ["Read", "Read()", "Read(a/b)", "Read(~/a)", "Read(**/a)", "Read(./a)", "Bash(/bin/rm:*)", "Bash(rm -rf /)", "NotATool(/a)", "/a", "Read(/a", ""]:
            self.assertEqual(launch.portable_deny_rule(same, "//w"), same, same)

    def test_only_the_deny_rules_come_along_and_the_switches_are_always_on(self):
        user = {"permissions": {"deny": ["Read(**/.env)", "Read(~/.ssh/**)"], "allow": ["Bash(python3:*)"], "ask": ["Bash(git push:*)"],
                                "defaultMode": "auto", "disableAutoMode": "enable", "disableBypassPermissionsMode": "enable",
                                "blockReadsOutsideWorkingDirectories": False},
                "statusLine": {"type": "command", "command": "x"}, "env": {"A": "1"}, "hooks": {"Stop": []}}
        project = {"permissions": {"deny": ["Read(./secrets/**)", "Read(**/.env)"], "allow": ["Bash(make:*)"]}}
        local = {"permissions": {"deny": ["Bash(curl:*)"], "allow": ["Bash(*)"]}}
        settings = launch.restricted_settings([(user, "~/.claude"), (project, "//w"), (local, "//w")])
        pins = {"disableAutoMode": "disable", "disableBypassPermissionsMode": "disable", "blockReadsOutsideWorkingDirectories": True}
        self.assertEqual(settings, {"permissions": dict(pins, deny=["Read(**/.env)", "Read(~/.ssh/**)", "Read(./secrets/**)", "Bash(curl:*)"])})
        for layers in [[], [({}, "~/.claude"), ({"permissions": {"allow": ["Bash(*)"]}}, "//w")], [({"permissions": "x"}, "//w"), ([], "//w")]]:
            self.assertEqual(launch.restricted_settings(layers), {"permissions": pins})

    def test_the_local_settings_of_a_repository_are_read_from_its_root(self):
        git = {"/Users/me/proj/.git", "/Users/me/.git", "/.git", "/srv/repo/.git"}
        def root(d):
            return launch.local_settings_directory(d, "/Users/me", lambda p: p in git)
        for d, want in [("/Users/me/proj", "/Users/me/proj"), ("/Users/me/proj/docs/回顧 資料", "/Users/me/proj"), ("/srv/repo/a/b", "/srv/repo"),
                        ("/Users/me/notes/2026", "/Users/me/notes/2026"), ("/Users/me", "/Users/me"), ("/opt/x", "/opt/x"), ("/", "/")]:
            self.assertEqual(root(d), want, d)

    def test_no_rule_for_a_path_or_action_that_would_need_quoting(self):
        good = "/Users/me/.config/cubi-sprint/bin/sprint-handback"
        self.assertEqual(launch.allow_rule(good, "estimate.suggest"), f"Bash({good} estimate.suggest:*)")
        for bad in ["/Users/first last/.config/cubi-sprint/bin/sprint-handback", "/Users/me/應用程式/x", "/x/h'", '/x/h"', "/x/h)", "/x/h;rm",
                    "/x/$HOME/h", "/x/h*", "~/.config/cubi-sprint/bin/sprint-handback", "bin/sprint-handback", ""]:
            self.assertIsNone(launch.allow_rule(bad, "estimate.suggest"), bad)
        for bad in ["review.update && rm", "review update", "review.update:*", "a/b", "更新", "", "x)"]:
            self.assertIsNone(launch.allow_rule(good, bad), bad)


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(os.path.realpath(self.tmp.name))
        self.home, self.code, self.data = root / "home", root / "code", root / "data"
        for d in (self.home / ".claude", self.code / ".claude", self.data / "briefs"):
            d.mkdir(parents=True)
        self.handback = root / "bin" / "sprint-handback"
        self.handback.parent.mkdir()
        self.handback.write_text("#!/bin/sh\n")
        self.handback.chmod(0o755)
        (self.home / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"deny": ["Read(/notes/**)"], "allow": ["Bash(*)"]}}))
        (self.code / ".claude" / "settings.json").write_text(json.dumps({"permissions": {"deny": ["Read(/secrets/**)"]}}))
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.home), "SPRINT_HANDBACK": str(self.handback), "SPRINT_HOST": "browser"})
        self.env.start()
        os.environ.pop("CUBI_SPRINT_DIR", None)   # restored with the rest at stop

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def make(self, actions=("estimate.suggest",)):
        return launch.command(str(self.data), str(self.code), "讀 '資料檔' 然後寫回", [str(self.data / "briefs")], list(actions))

    def test_the_command_is_cubis_restricted_session_with_the_handback_allowed(self):
        words = shlex.split(self.make())
        settings = words[words.index("--settings") + 1]
        self.assertEqual(words, ["cd", str(self.code), "&&", "claude", "--restricted", "--permission-mode", "dontAsk", "--strict-mcp-config",
                                 "--disable-slash-commands", "--tools", "Read,Grep,Glob,Bash", "--settings", settings,
                                 "--add-dir", str(self.data / "briefs"),
                                 "--allowedTools", f"Bash({self.handback} estimate.suggest:*)", "--", "讀 '資料檔' 然後寫回"])
        self.assertTrue(settings.startswith(str(self.data / "restricted-settings-")))
        written = json.loads(Path(settings).read_text())
        self.assertEqual(written["permissions"]["deny"], ["Read(~/.claude/notes/**)", f"Read(/{self.code}/secrets/**)"])
        self.assertNotIn("allow", json.dumps(written))

    def test_a_data_folder_of_its_own_goes_with_the_session(self):
        odd = str(self.data / "it's $(touch PWNED) `x`")
        with mock.patch.dict(os.environ, {"CUBI_SPRINT_DIR": odd}):
            words = shlex.split(self.make())
        self.assertEqual(words[:5], ["cd", str(self.code), "&&", f"CUBI_SPRINT_DIR={odd}", "claude"])

    def test_no_command_when_it_could_not_hold(self):
        cases = [({"SPRINT_HANDBACK": str(self.handback.parent / "with space" / "sprint-handback")}, "空白"),
                 ({"SPRINT_HANDBACK": str(self.handback.parent / "missing")}, "找不到")]
        for env, said in cases:
            with self.subTest(said=said), mock.patch.dict(os.environ, env):
                with self.assertRaisesRegex(ValueError, said):
                    self.make()
        with self.assertRaisesRegex(ValueError, "動作名稱"):
            self.make(["estimate.suggest && rm"])
        (self.code / ".claude" / "settings.json").write_text("{not json")
        with self.assertRaisesRegex(ValueError, "讀不懂"):
            self.make()
        with self.assertRaisesRegex(ValueError, "家目錄"):
            launch.command(str(self.data), str(self.home), "p", [], ["estimate.suggest"])
        self.assertEqual(list(self.data.glob("restricted-settings-*")), [])

    def test_the_data_file_names_the_handback_only_in_the_browser(self):
        payload = '{"why": "it\'s"}'
        browser = handback.write_back_command("/x/cubi", payload, "estimate.suggest")
        self.assertEqual(browser, f"{self.handback} estimate.suggest '{{\"why\": \"it'\\''s\"}}'")
        self.assertIn("寫回腳本的完整路徑", "".join(handback.write_back_rules()))
        with mock.patch.dict(os.environ, {"SPRINT_HOST": ""}):
            self.assertEqual(handback.write_back_command("/x/cubi", payload), "/x/cubi --tool-run sprint review.update '{\"why\": \"it'\\''s\"}'")
            self.assertIs(handback.write_back_rules(), handback.WRITE_BACK_RULES)


class BriefTests(CommandTests):
    """estimate.brief in the browser: the command is made before Jira is asked or anything written."""

    def setUp(self):
        super().setUp()
        self.store = Store(str(self.data))
        self.store.config.update(projectKey="PROJ", site="jira.example", pointsField="customfield_10016", estimateSessionDir=str(self.code))
        self.store.new_sprint("Sprint7", "", "2026-11-16", "2026-11-29")
        self.store.add_to_sprint("Sprint7", "PROJ-1")
        self.store.save()   # as between two actions: each runs in a process of its own
        self.store.close()
        self.store = Store(str(self.data))
        self.asked = []
        self.real = common.jira
        common.jira = lambda store: type("J", (), {"issue": lambda _, key, fields: self.asked.append(key) or {"key": key, "fields": {"summary": "s"}}})()

    def tearDown(self):
        common.jira = self.real
        self.store.close()
        super().tearDown()

    def test_estimate_brief_hands_out_the_command(self):
        out = sprint.ACTIONS["estimate.brief"](self.store, {"key": "PROJ-1"})
        self.assertIn(f"Bash({self.handback} estimate.suggest:*)", out["command"])
        self.assertIn(shlex.quote(out["file"]) if " " in out["file"] else out["file"], out["command"])
        text = Path(out["file"]).read_text()
        self.assertIn(f"{self.handback} estimate.suggest '", text)
        self.assertNotIn("--tool-run", text)
        self.assertEqual((self.asked, self.store.tickets["PROJ-1"]["suggestion"]["pending"]), (["PROJ-1"], True))

    def test_without_the_handback_nothing_is_written_or_asked(self):
        with mock.patch.dict(os.environ, {"SPRINT_HANDBACK": str(self.data / "missing")}):
            with self.assertRaisesRegex(ValueError, "找不到"):
                sprint.ACTIONS["estimate.brief"](self.store, {"key": "PROJ-1"})
        self.assertEqual((self.asked, list((self.data / "briefs").iterdir())), ([], []))
        self.assertNotIn("suggestion", self.store.tickets["PROJ-1"])


class HandbackScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.plugin = Path(self.tmp.name) / "plugin"
        self.plugin.mkdir()
        self.log = Path(self.tmp.name) / "ran.json"
        (self.plugin / "sprint.py").write_text(
            "import json, os, sys\n"
            f"json.dump({{'action': sys.argv[1:], 'stdin': sys.stdin.read(), 'cwd': os.getcwd(), "
            f"'env': [k for k in ('CUBI_BIN', 'SPRINT_HOST') if k in os.environ]}}, open({str(self.log)!r}, 'w'))\n")
        self.script = load_handback()

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, *args, plugin=None):
        with redirect_stderr(io.StringIO()) as err, mock.patch.dict(os.environ, {"CUBI_BIN": "/x/cubi", "SPRINT_HOST": "browser"}):
            code = self.script.main(["sprint-handback", *args], plugin=str(plugin or self.plugin))
        return code, err.getvalue()

    def test_it_hands_one_action_and_its_json_to_sprint(self):
        self.assertEqual(self.run_it("estimate.suggest", '{"key": "PROJ-1"}')[0], 0)
        ran = json.loads(self.log.read_text())
        self.assertEqual(ran, {"action": ["estimate.suggest"], "stdin": '{"key": "PROJ-1"}', "cwd": os.path.realpath(self.plugin), "env": []})

    def test_anything_else_is_refused_before_sprint_runs(self):
        for args, code in [((), 64), (("estimate.suggest",), 64), (("estimate.suggest", "{}", "x"), 64), (("estimate.suggestX", "{}"), 64),
                           (("config.set", "{}"), 64), (("review.update", "x" * (262_144 + 1)), 65), (("review.update", "\ud800"), 65)]:
            with self.subTest(args=[a[:20] for a in args]):
                self.assertEqual(self.run_it(*args)[0], code)
        self.assertEqual(self.run_it("review.update", "{}", plugin=Path(self.tmp.name) / "gone")[0], 69)
        self.assertFalse(self.log.exists())

    def test_the_installed_default_is_the_plugin_folder(self):
        self.assertEqual(self.script.PLUGIN, "~/Library/Application Support/cubi/plugins/sprint")
        self.assertEqual(set(self.script.ACTIONS), {k for k, v in json.loads((HERE / "manifest.json").read_text())["commands"].items() if v.get("sessionAllowed")})


if __name__ == "__main__":
    unittest.main()
