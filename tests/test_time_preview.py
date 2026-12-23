"""time.preview: before 加, what a 補記 would take from the session stretches it covers. What it says
must be what time.add then takes (hours_by_key before and after); a half-typed form answers no
overlaps rather than an error; and it is read only: through main(), no data file changes (bytes or
mtime, a file missing a default included) and Jira is never asked."""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

import autopush
import common
import sprint
import worklog
from store import Store
from tests.test_items import old_mark

T0 = 1795000020.0 - 1795000020.0 % 60          # a whole minute
H, M = 3600, 60


def at(t):
    return datetime.fromtimestamp(t).isoformat(timespec="minutes")


class NoJira:
    """Any Jira made here fails the test."""
    made = 0

    def __init__(self, *args, **kwargs):
        type(self).made += 1
        raise AssertionError("time.preview made a Jira")


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.dir.name, "data")
        self.store = Store(self.data)
        self.store.config.update(projectKey="PROJ", site="jira.example", netrc=os.path.join(self.dir.name, "no-netrc"))
        self.store.new_sprint("Sprint9", "", at(T0 - 24 * H)[:10], at(T0 + 24 * H)[:10])
        for key in ("PROJ-1", "PROJ-2", "PROJ-3"):
            self.store.add_to_sprint("Sprint9", key)

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def stretch(self, sid, start, end, shares=None, **extra):
        self.store.segments["sessions"].setdefault(sid, {})[str(int(start))] = {"end": end, "shares": shares or {}, "open": False, "name": "", **extra}

    def preview(self, start, minutes, key="PROJ-3"):
        return worklog.time_preview(self.store, {"key": key, "start": at(start), "minutes": minutes})

    def session_minutes(self):
        return {k: v["session"] / 60 for k, v in self.store.hours_by_key().items()}

    def assert_preview_is_what_add_takes(self, start, minutes, key="PROJ-3"):
        said = {o["label"]: o["minutes"] for o in self.preview(start, minutes, key)["overlaps"]}
        before = self.session_minutes()
        worklog.time_add(self.store, {"key": key, "start": at(start), "minutes": minutes, "kind": "開發"})
        after = self.session_minutes()
        took = {k: before.get(k, 0) - after.get(k, 0) for k in set(before) | set(after)}
        took = {k: v for k, v in took.items() if round(v) > 0}
        self.assertEqual(set(said), set(took), (said, took))
        for k, v in took.items():
            self.assertLessEqual(abs(said[k] - v), 1, (k, said[k], v))
        return said

    def test_shares_split_the_minutes_as_hours_by_key_does(self):
        self.stretch("s1", T0, T0 + 2 * H, {"PROJ-1": 50.0, "PROJ-2": 50.0})
        self.assertEqual(self.preview(T0 + 30 * M, 30)["overlaps"], [])                    # PROJ-3's: takes from neither
        said = self.assert_preview_is_what_add_takes(T0 + 30 * M, 30, "PROJ-1")
        self.assertEqual(said, {"PROJ-1": 15})

    def test_what_an_earlier_record_already_took_is_not_taken_again(self):
        self.stretch("s1", T0, T0 + 2 * H, {"PROJ-1": 100.0})
        old_mark(self.store.add_manual("PROJ-2", T0, 40))                                   # written up to 12-22: took PROJ-1's 40m
        said = self.assert_preview_is_what_add_takes(T0 + 20 * M, 40, "PROJ-1")
        self.assertEqual(said, {"PROJ-1": 20})

    def test_a_running_session_counts_up_to_its_last_update(self):
        self.stretch("s1", T0, T0 + H, {"PROJ-1": 100.0}, open=True)
        said = self.assert_preview_is_what_add_takes(T0 + 30 * M, 60, "PROJ-1")
        self.assertEqual(said, {"PROJ-1": 30})

    def test_a_work_item_and_an_unbound_stretch_are_named_and_nothing_is_said_without_overlap(self):
        self.stretch("s1", T0, T0 + H, item="內部工具維護", counted=True)
        self.stretch("s2", T0 + 2 * H, T0 + 3 * H)
        self.assertEqual(self.preview(T0 + 30 * M, 120)["overlaps"], [])                    # PROJ-3's: neither is its own
        item = {"key": "", "item": "內部工具維護", "start": at(T0 + 30 * M), "minutes": 120}
        # The item's own session is named; an unbound one never is (no record takes from it).
        self.assertEqual(worklog.time_preview(self.store, item)["overlaps"], [{"label": "內部工具維護", "minutes": 30}])
        self.assertEqual(self.preview(T0 + 4 * H, 30)["overlaps"], [])

    def test_a_half_typed_form_has_no_overlaps_not_an_error(self):
        self.stretch("s1", T0, T0 + 2 * H, {"PROJ-1": 100.0})
        for payload in ({"key": "PROJ-3", "start": at(T0), "minutes": ""}, {"key": "PROJ-3", "start": at(T0), "minutes": 0},
                        {"key": "PROJ-3", "start": at(T0), "minutes": -30}, {"key": "PROJ-3", "start": at(T0), "minutes": 24 * 60 + 1},
                        {"key": "PROJ-3", "start": "2026-12-1", "minutes": 30}, {"key": "PROJ-3", "start": "2026-12-15T1", "minutes": 30},
                        {"key": "", "item": "會議", "minutes": 30}):
            with self.subTest(payload=payload):
                self.assertEqual(worklog.time_preview(self.store, payload), {"overlaps": []})

    def test_the_same_rules_as_time_add_decide_what_is_half_typed(self):
        for payload in ({"key": "PROJ-3", "start": "2026-12-1", "minutes": 30}, {"key": "PROJ-3", "start": at(T0), "minutes": 0}):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    worklog.time_add(self.store, payload)


class ReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.dir.name, "data")
        store = Store(self.data)
        store.config.update(projectKey="PROJ", site="jira.example", netrc=os.path.join(self.dir.name, "no-netrc"), autoPushHours=True,
                            actualHoursField="customfield_00000")
        store.new_sprint("Sprint9", "", at(T0 - 24 * H)[:10], at(T0 + 24 * H)[:10])
        store.add_to_sprint("Sprint9", "PROJ-1")
        store.segments["sessions"]["s1"] = {str(int(T0)): {"end": T0 + H, "shares": {"PROJ-1": 100.0}, "open": False, "name": ""}}
        store.ticket("PROJ-1")["hoursPush"] = {"since": T0, "pending": True}
        store.save()
        # A file from before `timers` existed: loading fills it in, and a save would write it back.
        path = os.path.join(self.data, "segments.json")
        with open(path, encoding="utf-8") as f:
            segments = json.load(f)
        segments.pop("timers", None)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(segments, f)
        self.env = {k: os.environ.get(k) for k in ("CUBI_SPRINT_DIR", "CUBI_RENDER")}
        os.environ["CUBI_SPRINT_DIR"] = self.data

    def tearDown(self):
        for k, v in self.env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.dir.cleanup()

    def snapshot(self):
        out = {}
        for name in sorted(os.listdir(self.data)):
            if name.endswith(".json"):
                path = os.path.join(self.data, name)
                with open(path, "rb") as f:
                    out[name] = (f.read(), os.stat(path).st_mtime_ns)
        return out

    def run_main(self, action, payload):
        out, real = io.StringIO(), sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload, ensure_ascii=False))
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = sprint.main(["sprint.py", action])
        finally:
            sys.stdin = real
        return code, json.loads(out.getvalue())

    def test_a_preview_changes_no_file_and_asks_no_jira(self):
        for name in os.listdir(self.data):
            if name.endswith(".json"):
                os.utime(os.path.join(self.data, name), ns=(1_000_000_000, 1_000_000_000))   # any rewrite moves it
        before = self.snapshot()
        self.assertNotIn(b'"timers"', before["segments.json"][0])
        NoJira.made = 0
        with mock.patch.object(common, "Jira", NoJira), mock.patch.object(autopush, "Jira", NoJira):
            for render in (None, "1"):
                with self.subTest(CUBI_RENDER=render):
                    if render:
                        os.environ["CUBI_RENDER"] = render
                    else:
                        os.environ.pop("CUBI_RENDER", None)
                    code, out = self.run_main("time.preview", {"key": "PROJ-1", "start": at(T0 + 30 * M), "minutes": 60})
                    self.assertEqual(code, 0)
                    self.assertEqual(out["overlaps"], [{"label": "PROJ-1", "minutes": 30}])
                    self.assertEqual(self.snapshot(), before)
        self.assertEqual(NoJira.made, 0)

    def test_a_plain_read_through_the_usual_save_does_leave_a_trace(self):
        """The control: panel.state only reads, yet its save writes back the `timers` loading filled
        in. The snapshot sees that, so the test above would see a preview that saved."""
        before = self.snapshot()
        with mock.patch.object(common, "Jira", NoJira), mock.patch.object(autopush, "Jira", NoJira):
            code, out = self.run_main("panel.state", {})
        self.assertEqual(code, 0, out)
        after = self.snapshot()
        self.assertNotEqual(after["segments.json"], before["segments.json"])
        self.assertIn(b'"timers"', after["segments.json"][0])


if __name__ == "__main__":
    unittest.main()
