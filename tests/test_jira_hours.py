"""S4a-1: the actual hours Jira has for a ticket, read back with it on every way a ticket is read (a
sync's search, its one-by-one look for keys the search left out, a sprint's import, the read after an
estimate is written), and the panel's mark where Jira has more than was worked here. Jira is a fake;
keys and field ids are made up."""
import tempfile
import time
import unittest
from unittest import mock

import autopush
import common
import jira
import sprint   # before panel: panel → autopush → tickets → estimate_comment → panel only resolves from sprint's side
import panel
from jira import JiraError, parse_issue
from store import Store

POINTS, HOURS = "customfield_00001", "customfield_00000"


class FakeJira:
    """`hours` is what Jira holds in the actual-hours field per key (None: empty, so null in the
    answer); a key not in it answers without the field, as Jira does for a field it will not give.
    `refuse` makes any request that asks for the field a 400. `known` come back from a search, `slow`
    only from a direct look."""

    def __init__(self, known=(), slow=(), hours=None, refuse=False):
        self.known, self.slow, self.hours, self.refuse, self.calls = set(known), set(slow), hours or {}, refuse, []

    def issue_for(self, key, fields):
        f = {"summary": f"{key} 從 Jira 讀到的", "status": {"name": "進行中", "statusCategory": {"key": "indeterminate"}}}
        if HOURS in fields and key in self.hours:
            f[HOURS] = self.hours[key]
        return {"key": key, "fields": f}

    def search(self, jql, fields):
        self.calls.append(("search", HOURS in fields))
        if self.refuse and HOURS in fields:
            raise JiraError("POST /rest/api/3/search/jql → HTTP 400 欄位不能讀", 400)
        keys = [k for k in sorted(self.known) if k in jql] if jql.startswith("key in") else sorted(self.known)
        return [self.issue_for(k, fields) for k in keys]

    def issue(self, key, fields):
        self.calls.append(("issue", key, HOURS in fields))
        if self.refuse and HOURS in fields:
            raise JiraError(f"GET /rest/api/3/issue/{key} → HTTP 400 欄位不能讀", 400)
        if key in self.known or key in self.slow:
            return self.issue_for(key, fields)
        raise JiraError(f"GET /rest/api/3/issue/{key} → HTTP 404", 404)

    def set_field(self, key, field, value):
        self.calls.append(("set", key, field, value))

    def myself(self):
        return {"id": "me", "name": "我"}


class ParseTests(unittest.TestCase):
    def test_only_a_number_is_hours_and_a_missing_field_is_not_an_empty_one(self):
        def parse(fields, field=HOURS):
            return parse_issue({"key": "PROJ-1", "fields": fields}, POINTS, field)
        self.assertEqual((parse({HOURS: 7.5})["jiraHours"], parse({HOURS: 7.5})["jiraHoursSeen"]), (7.5, True))
        self.assertEqual(parse({HOURS: 3})["jiraHours"], 3.0)
        for value in (None, "3", True, [], {}):
            self.assertEqual((parse({HOURS: value})["jiraHours"], parse({HOURS: value})["jiraHoursSeen"]), (None, True), value)
        self.assertEqual((parse({})["jiraHours"], parse({})["jiraHoursSeen"]), (None, False))
        # Not asked for: the answer is what it always was, nothing about hours in it.
        self.assertNotIn("jiraHours", parse({HOURS: 7.5}, ""))
        self.assertNotIn("jiraHoursSeen", parse({HOURS: 7.5}, ""))


class ReadBackTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(self.dir.name)
        self.store.config.update(projectKey="PROJ", site="jira.example", jql="labels = {label}", pointsField=POINTS, actualHoursField=HOURS)
        self.store.new_sprint("Sprint7", "", "2026-11-16", "2026-11-29")
        for i in (1, 2):
            self.store.add_to_sprint("Sprint7", f"PROJ-{i}")
            self.store.ticket(f"PROJ-{i}").update(summary=f"本機的 {i}", status="待辦事項")
        # Saved and opened again, as an action finds it: Jira is asked without the lock (Store.away).
        self.store.save()
        self.store = Store(self.dir.name)
        self.real = common.jira

    def tearDown(self):
        common.jira = self.real
        self.store.close()
        self.dir.cleanup()

    def jira(self, **how):
        fake = FakeJira(**how)
        common.jira = lambda store: fake
        return fake

    def jira_hours(self, key):
        return self.store.tickets[key].get("jiraHours")

    def test_a_sync_reads_the_field_and_keeps_only_what_this_answer_gave(self):
        fake = self.jira(known={"PROJ-1", "PROJ-2"}, hours={"PROJ-1": 7.5, "PROJ-2": None})
        common.fetch_tickets(self.store, ["PROJ-1", "PROJ-2"])
        self.assertEqual(fake.calls, [("search", True)])
        self.assertEqual((self.jira_hours("PROJ-1"), self.jira_hours("PROJ-2")), (7.5, None))
        fake.hours = {}   # the field no longer comes back: what was read before is not kept
        common.fetch_tickets(self.store, ["PROJ-1"])
        self.assertIsNone(self.jira_hours("PROJ-1"))

    def test_without_a_usable_setting_the_field_is_not_asked_for_and_the_sync_goes_through(self):
        for setting in ("", "summary", "customfield_x"):
            self.store.config["actualHoursField"] = setting
            fake = self.jira(known={"PROJ-1"}, hours={"PROJ-1": 7.5})
            common.fetch_tickets(self.store, ["PROJ-1"])
            self.assertEqual(fake.calls, [("search", False)], setting)
            self.assertEqual(self.store.tickets["PROJ-1"]["summary"], "PROJ-1 從 Jira 讀到的")
            self.assertIsNone(self.jira_hours("PROJ-1"))

    def test_a_search_refused_over_the_field_is_asked_again_without_it_not_one_by_one(self):
        fake = self.jira(known={"PROJ-1", "PROJ-2"}, hours={"PROJ-1": 7.5}, refuse=True)
        common.fetch_tickets(self.store, ["PROJ-1", "PROJ-2"])
        self.assertEqual(fake.calls, [("search", True), ("search", False)])
        self.assertEqual(self.store.tickets["PROJ-2"]["summary"], "PROJ-2 從 Jira 讀到的")
        self.assertIsNone(self.jira_hours("PROJ-1"))

    def test_a_ticket_looked_up_by_itself_is_read_with_the_field_and_a_refusal_never_makes_it_look_gone(self):
        fake = self.jira(slow={"PROJ-1"}, hours={"PROJ-1": 4.0})
        common.fetch_tickets(self.store, ["PROJ-1"])
        self.assertEqual(fake.calls, [("search", True), ("issue", "PROJ-1", True)])
        self.assertEqual(self.jira_hours("PROJ-1"), 4.0)

        fake = self.jira(slow={"PROJ-1"}, hours={"PROJ-1": 4.0}, refuse=True)
        common.fetch_tickets(self.store, ["PROJ-1"])
        self.assertEqual(fake.calls[-2:], [("issue", "PROJ-1", True), ("issue", "PROJ-1", False)])
        self.assertNotIn("notFound", self.store.tickets["PROJ-1"])
        self.assertIsNone(self.jira_hours("PROJ-1"))

    def test_a_sprint_import_reads_the_field(self):
        fake = self.jira(known={"PROJ-1", "PROJ-2"}, hours={"PROJ-1": 2.0, "PROJ-2": 6.5})
        sprint.sprint_sync(self.store, {"label": "Sprint7"})
        self.assertIn(("search", True), fake.calls)
        self.assertEqual((self.jira_hours("PROJ-1"), self.jira_hours("PROJ-2")), (2.0, 6.5))

    def test_the_read_after_an_estimate_is_written_reads_the_field(self):
        fake = self.jira(known={"PROJ-1"}, hours={"PROJ-1": 3.0})
        sprint.estimate_set(self.store, {"key": "PROJ-1", "value": "2"})
        self.assertIn(("issue", "PROJ-1", True), fake.calls)
        self.assertEqual(self.jira_hours("PROJ-1"), 3.0)

    def test_the_panel_marks_a_ticket_whose_jira_hours_are_15_minutes_or_more_over_the_hours_worked(self):
        self.store.add_manual("PROJ-1", time.time() - 7200, 120)   # 2 h worked here
        for jira_hours, mark in ((2.25, 0.25), (2.24, None), (5.0, 3.0), (1.0, None), (None, None)):
            if jira_hours is None:
                self.store.ticket("PROJ-1").pop("jiraHours", None)
            else:
                self.store.ticket("PROJ-1")["jiraHours"] = jira_hours
            state = panel.panel_state(self.store, {"label": "Sprint7"})
            row = next(r for r in state["sprint"]["tickets"] if r["key"] == "PROJ-1")
            self.assertEqual(row.get("jiraAhead"), mark, jira_hours)
        self.assertEqual(common.JIRA_AHEAD_HOURS, 0.25)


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
