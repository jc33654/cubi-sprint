"""S4a-2: writing a ticket's hours to Jira never replaces more that Jira already has (put in by hand):
the automatic write reads Jira first and holds the ticket, within the hook's time budget; the button
asks first. Jira is a fake; keys and field ids are made up. (Moved here from test_jira_hours.py.)"""
import tempfile
import unittest
from unittest import mock

import autopush
import common
import sprint
from jira import JiraError
from store import Store

POINTS, HOURS = "customfield_00001", "customfield_00000"


# ---------- S4a-2: writing hours never replaces more that Jira has ----------

NOW = 1795334400.0   # 2026-11-18 inside Sprint7


class HoursJira:
    """Stands in for autopush.Jira and common.jira: `jira` is what the actual-hours field holds per
    key (absent from it: the field is not in the answer); every request takes `seconds` on the fake
    clock; `fail_read` makes reads fail; `during` runs while a read is being answered."""
    jira, calls, seconds, fail_read, during = {}, [], 0.0, None, None

    def __init__(self, *args, **kwargs):
        pass

    def issue(self, key, fields):
        HoursJira.calls.append(("read", key))
        Clock.now += HoursJira.seconds
        if HoursJira.during:
            HoursJira.during()
        if HoursJira.fail_read:
            raise HoursJira.fail_read
        f = {HOURS: HoursJira.jira[key]} if key in HoursJira.jira else {}
        return {"key": key, "fields": f}

    def set_field(self, key, field, value):
        HoursJira.calls.append(("write", key, value))
        Clock.now += HoursJira.seconds
        HoursJira.jira[key] = value


class Clock:
    now = 0.0


class HoursWriteTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(self.dir.name)
        self.store.config.update(projectKey="PROJ", site="jira.example", pointsField=POINTS, actualHoursField=HOURS, autoPushHours=True)
        self.store.new_sprint("Sprint7", "", "2026-11-16", "2026-11-29")
        for i in (1, 2, 3):
            self.store.add_to_sprint("Sprint7", f"PROJ-{i}")
            self.store.ticket(f"PROJ-{i}").update(summary=f"單 {i}")
        HoursJira.jira, HoursJira.calls, HoursJira.seconds, HoursJira.fail_read, HoursJira.during = {}, [], 0.0, None, None
        Clock.now = 0.0
        for target, value in (("autopush.Jira", HoursJira), ("autopush.time.monotonic", lambda: Clock.now), ("worklog.time.time", lambda: NOW)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.real = common.jira
        common.jira = lambda store: HoursJira()
        self.reopen()

    def tearDown(self):
        common.jira = self.real
        self.store.close()
        self.dir.cleanup()

    def reopen(self):
        self.store.save()
        self.store = Store(self.dir.name)

    def book(self, key, minutes):
        sprint.time_add(self.store, {"key": key, "minutes": minutes})
        self.reopen()

    def tick(self):
        sprint.tick(self.store, {"now": NOW, "sessions": []})
        self.reopen()

    def mark(self, key):
        return self.store.tickets[key].get("hoursPush")

    def writes(self):
        return [c for c in HoursJira.calls if c[0] == "write"]

    def test_more_in_jira_by_15_minutes_or_more_is_held_not_written_and_the_panel_is_told(self):
        HoursJira.jira = {"PROJ-1": 2.25, "PROJ-2": 2.24}
        self.book("PROJ-1", 120)
        self.book("PROJ-2", 120)
        self.tick()
        self.assertEqual(self.writes(), [("write", "PROJ-2", 2.0)])        # 0.24 over: rounding, written
        self.assertEqual({k: v for k, v in self.mark("PROJ-1").items() if k != "failedAt"},
                         {"since": NOW, "pending": False, "held": True, "jira": 2.25})
        self.assertEqual((self.store.tickets["PROJ-1"]["jiraHours"], self.store.tickets["PROJ-2"]["jiraHours"]), (2.25, 2.0))
        self.assertIsNone(self.mark("PROJ-2"))
        held = autopush.status(self.store)["held"]
        self.assertEqual(held, [{"key": "PROJ-1", "jira": 2.25, "hours": 2.0}])
        HoursJira.calls = []
        self.tick()                                                          # held: not asked again every minute
        self.assertEqual(HoursJira.calls, [])

    def test_an_empty_field_is_written_and_a_missing_one_is_never_written_blind(self):
        HoursJira.jira = {"PROJ-1": None}                                    # PROJ-2: the answer has no such field
        self.book("PROJ-1", 60)
        self.book("PROJ-2", 60)
        self.tick()
        self.assertEqual(self.writes(), [("write", "PROJ-1", 1.0)])
        self.assertEqual((self.mark("PROJ-2")["pending"], "讀不到" in self.mark("PROJ-2")["error"]), (False, True))
        self.assertIn("PROJ-2", autopush.status(self.store)["stopped"])
        HoursJira.calls = []
        self.tick()
        self.assertEqual(HoursJira.calls, [])

    def test_a_read_that_fails_writes_nothing_and_is_tried_again(self):
        HoursJira.jira, HoursJira.fail_read = {"PROJ-1": None}, JiraError("GET → 逾時")
        self.book("PROJ-1", 60)
        self.tick()
        self.assertEqual((self.writes(), self.mark("PROJ-1")["pending"]), ([], True))
        HoursJira.fail_read = None
        self.tick()
        self.assertEqual(self.writes(), [("write", "PROJ-1", 1.0)])

    def test_a_held_ticket_is_read_again_after_new_hours_or_a_retry(self):
        HoursJira.jira = {"PROJ-1": 3.0}
        self.book("PROJ-1", 60)
        self.tick()
        self.assertTrue(self.mark("PROJ-1")["held"])
        HoursJira.calls = []
        self.book("PROJ-1", 60)          # booked again (the same hour as the fake clock stands still): asked again, still held
        self.tick()
        self.assertEqual((HoursJira.calls, self.mark("PROJ-1")["held"]), ([("read", "PROJ-1")], True))
        sprint.hours_retry(self.store, {})
        self.reopen()
        HoursJira.jira = {"PROJ-1": 1.1}                                     # what was in Jira went down meanwhile: 0.1 over
        self.tick()
        self.assertEqual(self.writes(), [("write", "PROJ-1", 1.0)])
        self.assertIsNone(self.mark("PROJ-1"))

    def test_every_request_waits_on_the_budget_so_a_tick_stays_inside_15_seconds(self):
        for key in ("PROJ-1", "PROJ-2", "PROJ-3"):
            self.book(key, 60)
        HoursJira.jira = {"PROJ-1": None, "PROJ-2": None, "PROJ-3": None}
        HoursJira.seconds = autopush.REQUEST_TIMEOUT                         # every request takes its whole timeout
        self.tick()
        # read 1 (5 s), write 1 (10 s), read 2 starts at 10 s (not over), ends 15 s; nothing more.
        self.assertEqual(HoursJira.calls, [("read", "PROJ-1"), ("write", "PROJ-1", 1.0), ("read", "PROJ-2")])
        self.assertLessEqual(Clock.now, autopush.BUDGET + autopush.REQUEST_TIMEOUT)
        self.assertLess(autopush.BUDGET + autopush.REQUEST_TIMEOUT, 20)

    def test_what_was_written_while_jira_was_read_stays_and_the_hold_lands_on_it(self):
        HoursJira.jira = {"PROJ-1": 5.0}
        self.book("PROJ-1", 60)

        def meanwhile():
            other = Store(self.dir.name)
            other.add_manual("PROJ-2", NOW - 600, 10, note="同時記的")
            other.save()
        HoursJira.during = meanwhile
        self.tick()
        self.assertEqual([m.get("note") for m in self.store.segments["manual"]][-1], "同時記的")
        self.assertTrue(self.mark("PROJ-1")["held"])
        self.assertEqual(self.store.tickets["PROJ-1"]["jiraHours"], 5.0)

    def test_the_button_asks_before_writing_over_more_in_jira_and_writes_when_told(self):
        HoursJira.jira = {"PROJ-1": 4.0}
        self.store.config["autoPushHours"] = False
        self.book("PROJ-1", 60)
        state = sprint.hours_push(self.store, {"key": "PROJ-1"})
        self.reopen()
        self.assertEqual(state["hoursAsk"], {"key": "PROJ-1", "jira": 4.0, "hours": 1.0, "less": 3.0})
        self.assertEqual((self.writes(), self.store.tickets["PROJ-1"]["jiraHours"]), ([], 4.0))
        for told in ("true", 1):                                             # only true itself says yes
            sprint.hours_push(self.store, {"key": "PROJ-1", "overwrite": told})
            self.reopen()
        self.assertEqual(self.writes(), [])
        state = sprint.hours_push(self.store, {"key": "PROJ-1", "overwrite": True})
        self.reopen()
        self.assertNotIn("hoursAsk", state)
        self.assertEqual((self.writes(), self.store.tickets["PROJ-1"]["jiraHours"]), ([("write", "PROJ-1", 1.0)], 1.0))


if __name__ == "__main__":
    unittest.main()
