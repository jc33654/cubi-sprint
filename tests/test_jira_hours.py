"""S4a-1: the actual hours Jira has for a ticket, read back with it on every way a ticket is read (a
sync's search, its one-by-one look for keys the search left out, a sprint's import, the read after an
estimate is written), and the panel's mark where Jira has more than was worked here. Jira is a fake;
keys and field ids are made up."""
import tempfile
import time
import unittest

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


if __name__ == "__main__":
    unittest.main()
