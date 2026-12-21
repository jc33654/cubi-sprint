"""執行狀態 (progress.py): the user's own mark on a ticket beside Jira's status, from the list in the
settings, kept on this computer only. Inputs: the default list (store.DEFAULT_CONFIG), the limits in
panel.py and progress.py, and an issue as Jira answers one (the shape test_missing.py's issue() uses)."""
import tempfile
import unittest

import sprint
from common import apply_issue
from jira import parse_issue
from panel import PROGRESS_STATE_MAX, PROGRESS_STATES_MAX
from progress import NOTE_MAX
from store import DEFAULT_CONFIG, Store


class ProgressTests(unittest.TestCase):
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

    def mark(self, **p):
        state = sprint.ticket_progress(self.store, {"key": "PROJ-1", **p})
        self.reopen()
        return state

    def row(self, state):
        return next(t for t in state["sprint"]["tickets"] if t["key"] == "PROJ-1")

    def test_the_default_list_is_the_four_she_chose(self):
        self.assertEqual(DEFAULT_CONFIG["progressStates"], ["等出帳結果", "等確認", "code review", "等回應"])
        self.assertEqual(sprint.panel_state(self.store, {})["config"]["progressStates"], DEFAULT_CONFIG["progressStates"])
        self.assertIsNone(self.row(sprint.panel_state(self.store, {}))["progress"])

    def test_a_state_from_the_list_and_a_line_are_kept_and_shown_on_the_row(self):
        state = self.mark(state=" 等確認 ", note="等 PM 回")
        kept = self.store.tickets["PROJ-1"]["progress"]
        self.assertEqual((kept["state"], kept["note"]), ("等確認", "等 PM 回"))
        self.assertIsInstance(kept["at"], float)
        self.assertEqual(self.row(state)["progress"], kept)
        self.assertEqual(self.row(self.mark(state="code review"))["progress"]["note"], "")   # no note: empty

    def test_the_note_is_one_line_and_cut_to_its_limit(self):
        self.mark(state="等回應", note="第一行\n第二行\r\n  第三行  ")
        self.assertEqual(self.store.tickets["PROJ-1"]["progress"]["note"], "第一行 第二行 第三行")
        self.mark(state="等回應", note="字" * (NOTE_MAX + 5))
        self.assertEqual(self.store.tickets["PROJ-1"]["progress"]["note"], "字" * NOTE_MAX)

    def test_an_empty_state_clears_it_and_the_note(self):
        self.mark(state="等確認", note="x")
        self.assertIsNone(self.row(self.mark(state="", note="還在"))["progress"])
        self.assertIsNone(self.store.tickets["PROJ-1"]["progress"])

    def test_what_is_refused_stores_nothing(self):
        self.mark(state="等確認", note="原本的")
        for p, said in (({"state": "不在清單"}, "不在設定頁的執行狀態清單裡"),
                        ({"state": None}, "state 要是文字"),
                        ({"state": 3}, "state 要是文字"),
                        ({"key": "PROJ-404", "state": "等確認"}, "不認得 PROJ-404"),
                        ({"key": "proj-1", "state": "等確認"}, "單號格式不對")):
            with self.assertRaisesRegex(ValueError, said):
                sprint.ticket_progress(self.store, {"key": "PROJ-1", **p})
            self.reopen()
            self.assertEqual(self.store.tickets["PROJ-1"]["progress"]["note"], "原本的", p)
        self.assertNotIn("PROJ-404", self.store.tickets)

    def test_a_jira_sync_leaves_it_alone_even_when_the_ticket_is_done(self):
        self.mark(state="等出帳結果", note="週五出")
        issue = {"key": "PROJ-1", "fields": {"summary": "甲", "status": {"name": "完成", "statusCategory": {"key": "done"}}}}
        apply_issue(self.store, parse_issue(issue, "customfield_10016"))
        self.reopen()
        self.assertTrue(self.store.tickets["PROJ-1"]["done"])
        self.assertEqual(self.store.tickets["PROJ-1"]["progress"]["note"], "週五出")   # kept; the panel hides it while done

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


if __name__ == "__main__":
    unittest.main()
