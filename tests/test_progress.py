"""執行狀態 (progress.py): the user's own mark on a ticket beside Jira's status, from the list in the
settings, kept on this computer only, as a history: the row shows the newest entry, and each entry can
be changed or removed. Inputs: the default list (store.DEFAULT_CONFIG), the limits in panel.py and
progress.py, an issue as Jira answers one (the shape test_missing.py's issue() uses), and a ticket as
batch S2 stored it: `progress` = {"state", "note", "at"} or None (ea3c581 progress.py:21 and :26)."""
import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import sprint
from common import apply_issue
from jira import parse_issue
from panel import PROGRESS_STATE_MAX, PROGRESS_STATES_MAX
from progress import NOTE_MAX
from store import DEFAULT_CONFIG, Store


def clock(*times):
    """progress.py's own `time` only (date.today() elsewhere keeps the real clock): each call the next."""
    return mock.patch("progress.time", types.SimpleNamespace(time=iter(times).__next__))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(self.dir.name)
        self.store.new_sprint("Sprint7", "", "2026-11-16", "2026-11-29")
        self.store.add_to_sprint("Sprint7", "PROJ-1")
        self.store.save()
        self.store = Store(self.dir.name)

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def reopen(self):
        self.store.save()
        self.store = Store(self.dir.name)

    def act(self, action, **p):
        state = sprint.ACTIONS[action](self.store, {"key": "PROJ-1", **p})
        self.reopen()
        return state

    def mark(self, **p):
        return self.act("ticket.progress", **p)

    def row(self, state):
        return next(t for t in state["sprint"]["tickets"] if t["key"] == "PROJ-1")

    def log(self):
        return self.store.tickets["PROJ-1"].get("progressLog")

    def tickets_file(self):
        with open(os.path.join(self.dir.name, "tickets.json"), "rb") as f:
            return f.read()


class ProgressTests(Base):
    def test_the_default_list_is_the_four_she_chose(self):
        self.assertEqual(DEFAULT_CONFIG["progressStates"], ["等出帳結果", "等確認", "code review", "等回應"])
        self.assertEqual(sprint.panel_state(self.store, {})["config"]["progressStates"], DEFAULT_CONFIG["progressStates"])
        row = self.row(sprint.panel_state(self.store, {}))
        self.assertEqual((row["progress"], row["progressLog"]), (None, []))
        t = self.store.tickets["PROJ-1"]                                              # a new ticket: the new format only
        self.assertEqual((t.get("progressLog"), "progress" in t), ([], False))

    def test_a_state_from_the_list_and_a_line_are_kept_and_shown_on_the_row(self):
        state = self.mark(state=" 等確認 ", note="等 PM 回")
        kept = self.log()[-1]
        self.assertEqual((kept["state"], kept["note"]), ("等確認", "等 PM 回"))
        self.assertIsInstance(kept["at"], float)
        self.assertEqual(self.row(state)["progress"], kept)
        self.assertEqual(self.row(self.mark(state="code review"))["progress"]["note"], "")   # no note: empty

    def test_the_note_is_one_line_and_cut_to_its_limit(self):
        self.mark(state="等回應", note="第一行\n第二行\r\n  第三行  ")
        self.assertEqual(self.log()[-1]["note"], "第一行 第二行 第三行")
        self.mark(state="等回應", note="字" * (NOTE_MAX + 5))
        self.assertEqual(self.log()[-1]["note"], "字" * NOTE_MAX)

    def test_an_empty_state_clears_the_row_and_the_history_keeps_it(self):
        self.mark(state="等確認", note="x")
        state = self.mark(state="", note="還在")
        self.assertIsNone(self.row(state)["progress"])
        self.assertEqual([(e["state"], e["note"]) for e in self.row(state)["progressLog"]], [("等確認", "x"), ("", "")])
        self.assertEqual(self.row(self.mark(state="等回應"))["progress"]["state"], "等回應")   # marked again: back on the row

    def test_what_is_refused_stores_nothing(self):
        self.mark(state="等確認", note="原本的")
        for p, said in (({"state": "不在清單"}, "不在設定頁的執行狀態清單裡"),
                        ({"state": None}, "state 要是文字"),
                        ({"state": 3}, "state 要是文字"),
                        ({"state": "等確認", "note": " 原本的 "}, "跟最新一筆一樣，沒有另存"),
                        ({"key": "PROJ-404", "state": "等確認"}, "不認得 PROJ-404"),
                        ({"key": "proj-1", "state": "等確認"}, "單號格式不對")):
            with self.assertRaisesRegex(ValueError, said):
                sprint.ticket_progress(self.store, {"key": "PROJ-1", **p})
            self.reopen()
            self.assertEqual([e["note"] for e in self.log()], ["原本的"], p)
        self.assertNotIn("PROJ-404", self.store.tickets)

    def test_a_jira_sync_leaves_it_alone_even_when_the_ticket_is_done(self):
        self.mark(state="等出帳結果", note="週五出")
        issue = {"key": "PROJ-1", "fields": {"summary": "甲", "status": {"name": "完成", "statusCategory": {"key": "done"}}}}
        apply_issue(self.store, parse_issue(issue, "customfield_10016"))
        self.reopen()
        self.assertTrue(self.store.tickets["PROJ-1"]["done"])
        self.assertEqual(self.log()[-1]["note"], "週五出")   # kept; the panel hides it while done

    def test_a_state_taken_off_the_list_stays_on_its_ticket_but_cannot_be_chosen_again(self):
        self.mark(state="等回應")
        state = sprint.config_set(self.store, {"progressStates": ["等確認"]})
        self.reopen()
        self.assertEqual(self.row(state)["progress"]["state"], "等回應")
        with self.assertRaisesRegex(ValueError, "「等回應」不在設定頁的執行狀態清單裡"):
            sprint.ticket_progress(self.store, {"key": "PROJ-1", "state": "等回應"})
        self.assertIsNone(self.row(self.mark(state=""))["progress"])   # clearing it still works

    def test_the_list_in_the_settings_is_checked_before_anything_is_stored(self):
        ok = sprint.config_set(self.store, {"progressStates": [" 等 QA ", "code review"]})
        self.assertEqual(ok["config"]["progressStates"], ["等 QA", "code review"])
        self.assertEqual(sprint.config_set(self.store, {"progressStates": []})["config"]["progressStates"], [])
        sprint.config_set(self.store, {"progressStates": ["等確認"]})
        for bad, said in (([f"s{i}" for i in range(PROGRESS_STATES_MAX + 1)], f"最多 {PROGRESS_STATES_MAX} 個"),
                          ([" "], f"1 到 {PROGRESS_STATE_MAX} 個字"),
                          (["字" * (PROGRESS_STATE_MAX + 1)], f"1 到 {PROGRESS_STATE_MAX} 個字"),
                          (["等確認", " 等確認"], "重複了：等確認"),
                          ("等確認", "要是一串文字"),
                          ([1], "要是一串文字")):
            with self.assertRaisesRegex(ValueError, said):
                sprint.config_set(self.store, {"progressStates": bad, "hoursPerPoint": 4})
            self.assertEqual((self.store.config["progressStates"], self.store.config["hoursPerPoint"]), (["等確認"], 8), bad)
        at_limits = [f"{i:02d}" + "字" * (PROGRESS_STATE_MAX - 2) for i in range(PROGRESS_STATES_MAX)]
        self.assertEqual(sprint.config_set(self.store, {"progressStates": at_limits})["config"]["progressStates"], at_limits)


class HistoryTests(Base):
    def test_each_mark_is_added_oldest_first_and_the_row_shows_the_newest(self):
        with clock(100.0, 200.0, 300.0):
            self.mark(state="等確認", note="一")
            self.mark(state="code review", note="二")
            state = self.mark(state="code review", note="三")             # same state, a new line: kept
        self.assertEqual([(e["state"], e["note"], e["at"]) for e in self.log()],
                         [("等確認", "一", 100.0), ("code review", "二", 200.0), ("code review", "三", 300.0)])
        self.assertEqual(self.row(state)["progress"], {"state": "code review", "note": "三", "at": 300.0})
        self.assertEqual(self.row(state)["progressLog"], self.log())

    def test_saving_what_the_newest_already_says_is_refused_where_s2_replaced_it(self):
        # S2 (ea3c581) replaced the mark and its time on every 存; an old panel's 存 with nothing
        # changed now gets this refusal, and the history does not grow.
        self.mark(state="等確認", note="等 PM 回")
        before = self.tickets_file()
        with self.assertRaisesRegex(ValueError, "^跟最新一筆一樣，沒有另存$"):
            sprint.ticket_progress(self.store, {"key": "PROJ-1", "state": "等確認", "note": "等  PM 回\n"})
        self.reopen()
        self.assertEqual(self.tickets_file(), before)

    def test_a_clear_is_refused_when_there_is_nothing_to_clear(self):
        with self.assertRaisesRegex(ValueError, "現在沒有執行狀態，不用清掉"):
            sprint.ticket_progress(self.store, {"key": "PROJ-1", "state": ""})
        self.mark(state="等確認")
        self.mark(state="")
        with self.assertRaisesRegex(ValueError, "現在沒有執行狀態，不用清掉"):
            sprint.ticket_progress(self.store, {"key": "PROJ-1", "state": "", "note": "x"})
        self.reopen()
        self.assertEqual([e["state"] for e in self.log()], ["等確認", ""])

    def test_a_ticket_marked_in_batch_s2_reads_as_a_history_of_one(self):
        old = {"state": "等確認", "note": "等 PM 回", "at": 1795000000.0}           # ea3c581 progress.py:26
        t = self.store.tickets["PROJ-1"]
        t.pop("progressLog", None)
        t["progress"] = dict(old)
        row = self.row(sprint.panel_state(self.store, {}))
        self.assertEqual((row["progress"], row["progressLog"]), (old, [old]))
        t["progressLog"] = []                                                         # the new default does not hide it
        self.assertEqual(self.row(sprint.panel_state(self.store, {}))["progressLog"], [old])
        self.reopen()
        self.mark(state="code review")
        self.assertNotIn("progress", self.store.tickets["PROJ-1"])                   # written once: only the history
        self.assertEqual([e["state"] for e in self.log()], ["等確認", "code review"])
        self.assertEqual(self.log()[0], old)

    def test_a_ticket_cleared_in_batch_s2_has_no_history(self):
        t = self.store.tickets["PROJ-1"]
        t.pop("progressLog", None)
        t["progress"] = None                                                          # ea3c581 progress.py:21
        row = self.row(sprint.panel_state(self.store, {}))
        self.assertEqual((row["progress"], row["progressLog"]), (None, []))


class EditTests(Base):
    def setUp(self):
        super().setUp()
        with clock(100.0, 200.0, 300.0):
            self.mark(state="等確認", note="一")
            self.mark(state="")
            self.mark(state="code review", note="三")

    def entry(self, i):
        return {"index": i, "at": self.log()[i]["at"]}

    def test_a_change_keeps_when_it_was_marked_and_notes_when_it_was_changed(self):
        with clock(500.0):
            state = self.act("progress.update", **self.entry(0), state="等回應", note=" 改過 ")
        self.assertEqual(self.log()[0], {"state": "等回應", "note": "改過", "at": 100.0, "editedAt": 500.0})
        with clock(600.0):
            self.act("progress.update", **self.entry(0), state="等回應", note="又改")
        self.assertEqual((self.log()[0]["at"], self.log()[0]["editedAt"]), (100.0, 600.0))   # only the last change
        self.assertEqual(self.row(state)["progress"]["note"], "三")                         # not the newest: row as it was

    def test_changing_the_newest_changes_the_row(self):
        state = self.act("progress.update", **self.entry(2), state="code review", note="只改說明")
        self.assertEqual((self.row(state)["progress"]["state"], self.row(state)["progress"]["note"]), ("code review", "只改說明"))

    def test_a_state_taken_off_the_list_may_keep_its_entry_but_not_be_chosen(self):
        sprint.config_set(self.store, {"progressStates": ["等回應"]})
        self.reopen()
        self.act("progress.update", **self.entry(2), state="code review", note="清單拿掉了，只改說明")
        self.assertEqual(self.log()[2]["note"], "清單拿掉了，只改說明")
        with self.assertRaisesRegex(ValueError, "「等確認」不在設定頁的執行狀態清單裡"):
            sprint.progress_update(self.store, {"key": "PROJ-1", **self.entry(2), "state": "等確認"})

    def test_what_a_change_refuses_stores_nothing(self):
        before = self.tickets_file()
        for p, said in (({**self.entry(2), "state": "code review", "note": " 三 "}, "^沒有改變$"),
                        ({**self.entry(1), "state": "等確認"}, "清掉的那一筆不能改，只能刪"),
                        ({**self.entry(2), "state": " "}, "要選一個狀態"),
                        ({**self.entry(2), "state": None}, "state 要是文字"),
                        ({**self.entry(2), "state": "不在清單"}, "不在設定頁的執行狀態清單裡"),
                        ({"index": 3, "at": 300.0, "state": "等確認"}, "找不到這一筆執行狀態"),
                        ({"index": -1, "at": 300.0, "state": "等確認"}, "找不到這一筆執行狀態"),
                        ({"index": 2, "at": 200.0, "state": "等確認"}, "找不到這一筆執行狀態"),
                        ({"index": 2.0, "at": 300.0, "state": "等確認"}, "index 要是整數"),
                        ({"index": True, "at": 300.0, "state": "等確認"}, "index 要是整數"),
                        ({"index": 2, "at": "300", "state": "等確認"}, "at 要是數字"),
                        ({"index": 2, "state": "等確認"}, "at 要是數字"),
                        ({"key": "PROJ-404", **self.entry(2), "state": "等確認"}, "不認得 PROJ-404")):
            with self.subTest(p=p), self.assertRaisesRegex(ValueError, said):
                sprint.progress_update(self.store, {"key": "PROJ-1", **p})
            self.reopen()
            self.assertEqual(self.tickets_file(), before, p)

    def test_removing_the_newest_makes_the_one_before_it_the_newest(self):
        state = self.act("progress.remove", **self.entry(2))
        self.assertEqual([e["state"] for e in self.log()], ["等確認", ""])
        self.assertIsNone(self.row(state)["progress"])                             # the one before is a clear
        state = self.act("progress.remove", **self.entry(1))
        self.assertEqual(self.row(state)["progress"]["note"], "一")
        state = self.act("progress.remove", **self.entry(0))
        self.assertEqual((self.row(state)["progress"], self.row(state)["progressLog"]), (None, []))

    def test_removing_one_in_the_middle_keeps_the_others_as_they_were(self):
        self.act("progress.remove", **self.entry(1))
        self.assertEqual([(e["state"], e["at"]) for e in self.log()], [("等確認", 100.0), ("code review", 300.0)])

    def test_what_a_removal_refuses_stores_nothing(self):
        before = self.tickets_file()
        for p, said in (({"index": 3, "at": 300.0}, "找不到這一筆執行狀態"),
                        ({"index": 0, "at": 300.0}, "找不到這一筆執行狀態"),
                        ({"index": "0", "at": 100.0}, "index 要是整數"),
                        ({"index": 0, "at": float("nan")}, "at 要是數字"),
                        ({"key": "PROJ-404", "index": 0, "at": 100.0}, "不認得 PROJ-404")):
            with self.subTest(p=p), self.assertRaisesRegex(ValueError, said):
                sprint.progress_remove(self.store, {"key": "PROJ-1", **p})
            self.reopen()
            self.assertEqual(self.tickets_file(), before, p)

    def test_a_ticket_marked_in_batch_s2_can_be_changed_and_removed(self):
        t = self.store.tickets["PROJ-1"]
        t.pop("progressLog")
        t["progress"] = {"state": "等確認", "note": "舊的", "at": 1795000000.0}     # ea3c581 progress.py:26
        self.reopen()
        self.act("progress.update", index=0, at=1795000000.0, state="等確認", note="改了")
        self.assertNotIn("progress", self.store.tickets["PROJ-1"])
        self.assertEqual((self.log()[0]["note"], self.log()[0]["at"]), ("改了", 1795000000.0))
        self.act("progress.remove", index=0, at=1795000000.0)
        self.assertEqual(self.log(), [])


class ThroughMainTests(Base):
    """The way cubi runs them: stdin JSON in, stdout JSON out, the data directory from the environment."""

    def setUp(self):
        super().setUp()
        with clock(100.0, 200.0):
            self.mark(state="等確認", note="一")
            self.mark(state="等回應", note="二")
        self.store.close()
        self.env = os.environ.get("CUBI_SPRINT_DIR")
        os.environ["CUBI_SPRINT_DIR"] = self.dir.name

    def tearDown(self):
        if self.env is None:
            os.environ.pop("CUBI_SPRINT_DIR", None)
        else:
            os.environ["CUBI_SPRINT_DIR"] = self.env
        super().tearDown()

    def main(self, action, payload):
        out, real = io.StringIO(), sys.stdin
        sys.stdin = io.StringIO(json.dumps(payload, ensure_ascii=False))
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                code = sprint.main(["sprint.py", action])
        finally:
            sys.stdin = real
        self.assertEqual(code, 0)
        return json.loads(out.getvalue())

    def saved(self):
        with open(os.path.join(self.dir.name, "tickets.json"), encoding="utf-8") as f:
            return json.load(f)["PROJ-1"]["progressLog"]

    def test_a_change_and_a_removal_are_stored(self):
        out = self.main("progress.update", {"key": "PROJ-1", "index": 0, "at": 100.0, "state": "等確認", "note": "改了"})
        self.assertNotIn("error", out)
        self.assertEqual(self.saved()[0]["note"], "改了")
        self.assertEqual(self.saved()[0]["at"], 100.0)
        out = self.main("progress.remove", {"key": "PROJ-1", "index": 1, "at": 200.0})
        self.assertEqual(self.row(out)["progress"]["note"], "改了")
        self.assertEqual([e["note"] for e in self.saved()], ["改了"])

    def test_a_refusal_leaves_the_files_alone(self):
        before = self.tickets_file()
        for action, payload, said in (("progress.update", {"key": "PROJ-1", "index": 1, "at": 100.0, "state": "等確認"}, "找不到這一筆"),
                                      ("progress.remove", {"key": "PROJ-1", "index": 5, "at": 100.0}, "找不到這一筆"),
                                      ("progress.remove", {"key": "PROJ-1", "index": [0], "at": 100.0}, "index 要是整數"),
                                      ("ticket.progress", {"key": "PROJ-1", "state": "等回應", "note": "二"}, "跟最新一筆一樣")):
            with self.subTest(action=action, payload=payload):
                self.assertIn(said, self.main(action, payload)["error"])
                self.assertEqual(self.tickets_file(), before)


if __name__ == "__main__":
    unittest.main()
