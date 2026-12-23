"""S4: a 補記 or a booked timer written from now on (`overOwn`) takes its minutes out of its own ticket's
session time only (its share of a split stretch), or with no ticket out of its own work item's; other
tickets' and items' sessions and unbound ones keep theirs. Records from before (`overSession`) count
exactly as they did: their sums are pinned to what b7c1d7e gives."""
import copy
import hashlib
import json
import random
from datetime import datetime

import autopush
import worklog
from review import sprint_range
from tests.test_dedupe import old_records
from tests.test_items import Base, H, T0, old_mark, sess

M = 60.0


def at(ts):
    return datetime.fromtimestamp(ts).isoformat(timespec="minutes")


# Records as cubi-sprint b7c1d7e writes them, every manual one marked `overSession`: made there with its
# real functions (record_segments, session_bind, worklog.time_add, timer_start/timer_stop) in a throwaway
# Store, copied as they came out. Changed: `id` (uuid4) to r1..r10 and `added` (time.time()) to 1..22, in
# the same order. Left out: tickets and bindings, which none of the sums below read. Script and output:
# cubi-review/sprint-opt/s4-1/fixture/.
OLD = {'manual': [{'added': 6, 'calendar': False, 'end': 1794970800.0, 'id': 'r1', 'key': 'PROJ-1', 'kind': '開發', 'note': '', 'overSession': True, 'start': 1794967200.0},
            {'added': 7, 'calendar': False, 'end': 1794979800.0, 'id': 'r2', 'key': 'PROJ-2', 'kind': '開發', 'note': '', 'overSession': True, 'start': 1794976200.0},
            {'added': 8, 'calendar': False, 'counted': True, 'end': 1794988800.0, 'id': 'r3', 'item': '會議', 'key': None, 'kind': '會議', 'note': '', 'overSession': True, 'sprint': 'Sprint7', 'start': 1794987000.0},
            {'added': 9, 'calendar': False, 'counted': False, 'end': 1794992400.0, 'id': 'r4', 'item': '小工具開發', 'key': None, 'kind': '會議', 'note': '', 'overSession': True, 'sprint': 'Sprint7', 'start': 1794990600.0},
            {'added': 10, 'calendar': False, 'end': 1794998700.0, 'id': 'r5', 'key': 'PROJ-1', 'kind': '開發', 'note': '', 'overSession': True, 'start': 1794996900.0},
            {'added': 13, 'calendar': True, 'end': 1795008600.0, 'id': 'r6', 'key': 'PROJ-1', 'kind': '計時', 'note': '', 'overSession': True, 'reason': '', 'session': 's6', 'shares': {'PROJ-1': 100.0}, 'start': 1795005000.0},
            {'added': 15, 'calendar': True, 'end': 1795017600.0, 'id': 'r7', 'key': 'PROJ-1', 'kind': '計時', 'note': '', 'overSession': True, 'reason': '', 'session': 's8', 'shares': {'PROJ-1': 60.0, 'PROJ-2': 40.0}, 'start': 1795015800.0},
            {'added': 18, 'calendar': False, 'end': 1795055400.0, 'id': 'r8', 'key': 'PROJ-1', 'kind': '開發', 'note': '', 'overSession': True, 'start': 1795053600.0},
            {'added': 21, 'calendar': False, 'end': 1796180400.0, 'id': 'r9', 'key': 'PROJ-2', 'kind': '開發', 'note': '', 'overSession': True, 'start': 1796176800.0},
            {'added': 22, 'calendar': False, 'counted': True, 'end': 1796194800.0, 'id': 'r10', 'item': '會議', 'key': None, 'kind': '會議', 'note': '', 'overSession': True, 'sprint': 'Sprint8', 'start': 1796191200.0}],
 'sessions': {'s1': {'1794963600': {'added': 1, 'end': 1794970800.0, 'name': 's1', 'open': False, 'shares': {'PROJ-1': 100}}},
              's10': {'1795050000': {'added': 17, 'end': 1795057200.0, 'name': 's10', 'open': False, 'shares': {'PROJ-1': 100}}},
              's11': {'1796173200': {'added': 19, 'end': 1796180400.0, 'name': 's11', 'open': False, 'shares': {'PROJ-1': 100}}},
              's12': {'1796173200': {'added': 20, 'end': 1796180400.0, 'name': 's12', 'open': False, 'shares': {'PROJ-2': 100}}},
              's2': {'1794963600': {'added': 2, 'end': 1794970800.0, 'name': 's2', 'open': False, 'shares': {'PROJ-2': 100}}},
              's3': {'1794974400': {'added': 3, 'end': 1794981600.0, 'name': 's3', 'open': False, 'shares': {'PROJ-1': 50, 'PROJ-2': 50}}},
              's4': {'1794985200': {'added': 4, 'counted': False, 'end': 1794992400.0, 'item': '小工具開發', 'name': 's4', 'open': False, 'shares': {}}},
              's5': {'1794996000': {'added': 5, 'end': 1794999600.0, 'name': 's5', 'open': False, 'shares': {}}},
              's6': {'1795003200': {'added': 11, 'end': 1795010400.0, 'name': 's6', 'open': False, 'shares': {'PROJ-1': 100.0}}},
              's7': {'1795003200': {'added': 12, 'end': 1795010400.0, 'name': 's7', 'open': False, 'shares': {'PROJ-2': 100}}},
              's8': {'1795014000': {'added': 14, 'end': 1795021200.0, 'name': 's8', 'open': False, 'shares': {'PROJ-1': 60.0, 'PROJ-2': 40.0}}},
              's9': {'1795050000': {'added': 16, 'end': 1795057200.0, 'name': 's9', 'open': False, 'shares': {'PROJ-1': 100}}}},
 'sprints': {'current': 'Sprint8',
             'items': {'小工具開發': {'counted': False}, '會議': {'counted': True}},
             'sprints': {'Sprint7': {'end': '2026-11-27',
                                     'goal': '',
                                     'keys': ['PROJ-1', 'PROJ-2'],
                                     'label': 'Sprint7',
                                     'name': 'Sprint7',
                                     'review': {'suggestions': [], 'summary': '', 'thanks': [], 'toImprove': [], 'wentWell': []},
                                     'start': '2026-11-16'},
                         'Sprint8': {'end': '2026-12-11',
                                     'goal': '',
                                     'keys': ['PROJ-1', 'PROJ-2'],
                                     'label': 'Sprint8',
                                     'name': 'Sprint8',
                                     'review': {'suggestions': [], 'summary': '', 'thanks': [], 'toImprove': [], 'wentWell': []},
                                     'start': '2026-11-30'}}}}


def old_store(store):
    """The b7c1d7e records above plus test_dedupe's records from before batch 19, their two sessions
    renamed old-s1 and old-s2 so they do not replace s1 and s2."""
    old_records(store)
    seg = store.segments
    seg["sessions"] = {"old-" + sid: s for sid, s in seg["sessions"].items()}
    for m in seg["manual"]:
        if m.get("session"):
            m["session"] = "old-" + m["session"]
    seg["sessions"].update(copy.deepcopy(OLD["sessions"]))
    seg["manual"] += copy.deepcopy(OLD["manual"])
    store.sprints.update(copy.deepcopy(OLD["sprints"]))


def sums(store):
    """Everything the old records' hours show up in."""
    out = {"all": store.hours_by_key(), "sprints": {}, "sessionHours": sorted([list(k), v] for k, v in
                                                                               ((tuple(str(x) for x in k), v) for k, v in worklog.session_hours(store).items())),
           "sessionSeconds": {}, "touched": {m["id"]: autopush.touched(store, m) for m in store.segments["manual"]}}
    for s in store.sprints["sprints"].values():
        since, until = sprint_range(s)
        out["sprints"][s["label"]] = {"hours": store.hours_by_key(since, until), "items": store.item_work(s)}
    for sid, sess in store.segments["sessions"].items():
        keys = sorted({k for seg in sess.values() for k in (seg.get("shares") or {})})
        out["sessionSeconds"][sid] = [store.session_seconds(sid)] + [store.session_seconds(sid, key=k) for k in keys]
    return out


def digest(store):
    return hashlib.sha256(json.dumps(sums(store), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class OwnCutTests(Base):
    def rec(self, key, start, minutes, **more):
        return self.store.add_manual(key, start, minutes, **more)

    def total(self, key):
        return self.store.hours_by_key().get(key, {}).get("total", 0.0)

    # ---------- records from before ----------

    def test_old_records_count_exactly_as_b7c1d7e_counts_them(self):
        old_store(self.store)
        self.assertEqual(digest(self.store), "425cd3dec544b3fca004b877c8a081d6ddcf8929a4dcb84e58d73188e27d432f")

    def test_old_records_at_fractions_of_a_second_count_exactly_as_b7c1d7e_counts_them(self):
        # Real times are time.time() stamps: whole hours hid a float sum added up in another order.
        # Every stretch above ends a fraction of a second later and is cut in two by an overSession
        # 補記 (add_manual, its mark swapped as old_mark does). The digest is what b7c1d7e gives for
        # the same steps (cubi-review/sprint-opt/s4-1/fixture/frac-digest.py).
        old_store(self.store)
        r = random.Random(11)
        for n, (sid, start, seg) in enumerate(((sid, start, seg) for sid, stretches in sorted(self.store.segments["sessions"].items())
                                               for start, seg in stretches.items()), 1):
            seg["end"] += r.random()
            m = old_mark(self.store.add_manual("PROJ-1", (float(start) + seg["end"]) / 2 + r.random(), 10 + r.random()))
            m["id"], m["added"] = "z%d" % n, 100 + n
        self.assertEqual(digest(self.store), "227d01d28158ea501726e038a767036a1e4727aac2bdfbe1be66358be61b7355")

    def test_a_tickets_share_of_a_session_cut_in_pieces_is_summed_as_before(self):
        # A session on three tickets, two stretches each cut in two: PROJ-1's share of the four pieces
        # summed at once and per stretch differ in the last bit. The value is b7c1d7e's for these steps
        # (cubi-review/sprint-opt/s4-1/fixture/grp-vals.py, trial 4).
        for key in ("PROJ-1", "PROJ-2", "PROJ-3"):
            self.store.bind("s1", key)
        self.report("s1", [(1794470400.218781, 1794477600.4596035, False), (1794481200.2897816, 1794488400.0214896, False)])
        for start, minutes in ((1794474001.1767704, 10.556454322652433), (1794484800.79793, 10.185906265894717)):
            old_mark(self.store.add_manual("PROJ-1", start, minutes))
        self.assertEqual(self.store.session_seconds("s1", key="PROJ-1"), 4384.87462131586)

    def test_an_old_record_still_takes_from_every_tickets_session(self):
        seg = self.store.segments
        seg["sessions"]["s3"] = copy.deepcopy(OLD["sessions"]["s3"])          # PROJ-1 50% / PROJ-2 50%, 2 h
        r2 = copy.deepcopy(OLD["manual"][1])                                   # PROJ-2's hour in its middle
        seg["manual"].append(r2)
        self.assertEqual((r2["id"], r2.get("overSession")), ("r2", True))
        b = self.store.hours_by_key()
        self.assertEqual((b["PROJ-1"]["total"], b["PROJ-2"]["total"]), (0.5 * H, 1.5 * H))
        seg["manual"] = [self.rec("PROJ-2", r2["start"], 60)]                  # the same hour written now
        b = self.store.hours_by_key()
        self.assertEqual((b["PROJ-1"]["total"], b["PROJ-2"]["total"]), (1.0 * H, 1.5 * H))

    def test_a_record_made_old_has_the_keys_b7c1d7e_wrote(self):
        old = {m["id"]: m for m in OLD["manual"]}
        self.assertEqual(set(old_mark(self.rec("PROJ-1", T0, 60))), set(old["r1"]))
        self.assertEqual(set(old_mark(self.rec(None, T0, 30, kind="會議", sprint="Sprint7", counted=True, item="會議"))), set(old["r3"]))

    def test_old_and_new_records_over_the_same_minutes(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 50, "PROJ-2": 50})
        old_mark(self.rec("PROJ-2", T0 + 0.5 * H, 60))                       # takes from both halves
        self.rec("PROJ-1", T0 + H, 60)                                         # takes from PROJ-1's half only
        self.assertEqual((self.total("PROJ-1"), self.total("PROJ-2")), (1.25 * H, 1.5 * H))

    def test_editing_an_old_record_keeps_its_mark_and_its_rule(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 100})
        old = old_mark(self.rec("PROJ-2", T0, 60))
        worklog.time_update(self.store, {"id": old["id"], "start": at(T0 + H)})
        self.assertEqual((old["start"], old.get("overSession"), "overOwn" in old), (T0 + H, True, False))
        self.assertEqual((self.total("PROJ-1"), self.total("PROJ-2")), (1.0 * H, 1.0 * H))

    # ---------- records from now on ----------

    def test_another_tickets_session_alongside_keeps_its_time(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 100})
        self.report("s2", [(T0, T0 + 2 * H, False)], {"PROJ-2": 100})
        self.rec("PROJ-1", T0 + H, 60)
        b = self.store.hours_by_key()
        self.assertEqual((b["PROJ-1"]["session"], b["PROJ-1"]["manual"], b["PROJ-2"]["total"]), (1.0 * H, 1.0 * H, 2.0 * H))
        self.assertEqual((self.store.session_seconds("s1"), self.store.session_seconds("s2")), (1.0 * H, 2.0 * H))

    def test_a_split_session_gives_only_the_records_tickets_share(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 50, "PROJ-2": 50})
        self.rec("PROJ-1", T0, 60)
        self.assertEqual((self.total("PROJ-1"), self.total("PROJ-2")), (1.5 * H, 1.0 * H))
        self.assertEqual([self.store.session_seconds("s1", key=k) for k in (None, "PROJ-1", "PROJ-2")], [1.5 * H, 0.5 * H, 1.0 * H])

    def test_a_record_split_over_tickets_takes_each_ones_share_and_no_other(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 50, "PROJ-2": 30, "PROJ-3": 20})
        self.rec("PROJ-1", T0, 60)["shares"] = {"PROJ-1": 60, "PROJ-2": 40}    # as timer_stop writes it
        got = [round(self.total(k) / H, 9) for k in ("PROJ-1", "PROJ-2", "PROJ-3")]
        self.assertEqual(got, [0.5 + 0.6, 0.3 + 0.4, 0.4])

    def test_work_with_no_ticket_takes_from_its_own_items_sessions_only(self):
        self.bind("s4", "小工具開發")
        self.report("s4", [(T0, T0 + 2 * H, False)])
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 100})
        worklog.time_add(self.store, {"key": "", "start": at(T0), "minutes": 30, "kind": "會議", "item": "會議", "newItem": True})
        self.assertEqual([w["seconds"] for w in self.store.item_work(self.store.current_sprint())], [2.0 * H])
        worklog.time_add(self.store, {"key": "", "start": at(T0 + H), "minutes": 30, "kind": "開發", "item": "小工具開發"})
        self.assertEqual([(w["item"], w["seconds"]) for w in self.store.item_work(self.store.current_sprint())], [("小工具開發", 1.5 * H)])
        self.assertEqual((self.total("PROJ-1"), self.store.session_seconds("s4")), (2.0 * H, 1.5 * H))

    def test_a_tickets_record_leaves_a_work_items_session_alone(self):
        self.bind("s4", "小工具開發")
        self.report("s4", [(T0, T0 + 2 * H, False)])
        self.rec("PROJ-1", T0, 60)
        self.assertEqual([w["seconds"] for w in self.store.item_work(self.store.current_sprint())], [2.0 * H])

    def test_an_unbound_session_keeps_its_time(self):
        self.report("s5", [(T0, T0 + H, False)], {})
        self.rec("PROJ-1", T0, 30)
        self.rec(None, T0, 30, kind="會議", sprint="Sprint7", counted=True)
        self.assertEqual(self.store.session_seconds("s5"), H)

    def test_a_timer_over_its_own_session_counts_its_length_once(self):
        self.store.bind("s1", "PROJ-1")
        self.report("s1", [(T0, T0 + H, False)])
        self.store.timer_start("s1", T0)
        self.store.timer_stop("s1", T0 + H)
        self.assertEqual((self.total("PROJ-1"), self.store.session_seconds("s1"), self.store.session_seconds("s1", key="PROJ-1")), (H, H, H))
        self.store.bind("s8", "PROJ-1")
        self.store.bind("s8", "PROJ-2")
        self.store.set_shares("s8", {"PROJ-1": 60, "PROJ-2": 40})
        self.report("s8", [(T0 + 2 * H, T0 + 3 * H, False)])
        self.store.timer_start("s8", T0 + 2 * H)
        self.store.timer_stop("s8", T0 + 3 * H)
        self.assertEqual(self.store.session_seconds("s8"), H)
        self.assertEqual((round(self.total("PROJ-1") / H, 9), round(self.total("PROJ-2") / H, 9)), (1.6, 0.4))

    def test_a_ticket_let_go_while_timing_gets_none_of_the_session(self):
        # The timer is split over what is bound when it stops (timers.py); its session's own time
        # before that gives way to it whatever it was bound to then.
        self.store.bind("s1", "PROJ-1")
        self.store.bind("s1", "PROJ-2")
        self.store.timer_start("s1", T0)
        self.report("s1", [(T0, T0 + H, False)])
        self.store.unbind("s1", "PROJ-2")
        self.report("s1", [(T0, T0 + H, False), (T0 + H, T0 + 2 * H, False)])
        self.store.timer_stop("s1", T0 + 2 * H)
        self.assertEqual((self.store.session_seconds("s1"), self.total("PROJ-1"), self.total("PROJ-2")), (2 * H, 2 * H, 0.0))
        # A 補記 for PROJ-2 over that first hour: PROJ-2's half of it already gave way to the timer,
        # so the preview names nothing and adding takes nothing.
        p = {"key": "PROJ-2", "start": at(T0 + 15 * M), "minutes": 30}
        self.assertEqual(worklog.time_preview(self.store, p)["overlaps"], [])
        worklog.time_add(self.store, {**p, "kind": "開發"})
        self.assertEqual((self.store.session_seconds("s1"), self.total("PROJ-1"), self.total("PROJ-2")), (2 * H, 2 * H, 30 * M))

    def test_a_work_item_let_go_while_timing_gets_none_of_the_session(self):
        self.bind("s1", "甲項")
        self.store.timer_start("s1", T0)
        self.report("s1", [(T0, T0 + H, False)])
        worklog.session_unbind(self.store, {**sess("s1", []), "input": "甲項"})
        self.bind("s1", "乙項")
        self.report("s1", [(T0, T0 + H, False), (T0 + H, T0 + 2 * H, False)])
        entry, _ = self.store.timer_stop("s1", T0 + 2 * H)
        self.assertEqual(entry["item"], "乙項")
        self.assertEqual((self.store.session_seconds("s1"), self.store.item_work(self.store.current_sprint())), (2 * H, []))

    def test_a_ticket_bound_while_timing_gets_its_share_of_the_whole_timer(self):
        self.store.bind("s1", "PROJ-1")
        self.store.timer_start("s1", T0)
        self.report("s1", [(T0, T0 + H, False)])
        self.store.bind("s1", "PROJ-2")
        self.report("s1", [(T0, T0 + H, False), (T0 + H, T0 + 2 * H, False)])
        self.store.timer_stop("s1", T0 + 2 * H)
        self.assertEqual((self.store.session_seconds("s1"), self.total("PROJ-1"), self.total("PROJ-2")), (2 * H, H, H))

    def test_a_timer_leaves_the_session_alongside_alone(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 100})
        self.report("s2", [(T0, T0 + 2 * H, False)], {"PROJ-2": 100})
        self.store.bind("s1", "PROJ-1")
        self.store.timer_start("s1", T0 + H)
        self.store.timer_stop("s1", T0 + 2 * H)
        self.assertEqual((self.total("PROJ-1"), self.total("PROJ-2")), (2.0 * H, 2.0 * H))

    def test_two_sessions_on_one_ticket_still_count_once(self):
        self.report("s9", [(T0, T0 + 2 * H, False)], {"PROJ-1": 100})
        self.report("s10", [(T0, T0 + 2 * H, False)], {"PROJ-1": 100})
        self.rec("PROJ-1", T0 + H, 30)
        self.assertEqual(self.total("PROJ-1"), 2.0 * H)
        self.assertEqual((self.store.session_seconds("s9"), self.store.session_seconds("s10")), (1.5 * H, 1.5 * H))

    # ---------- what the panel is told, and Jira ----------

    def test_the_preview_names_the_records_own_ticket_or_item_only(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 50, "PROJ-2": 50})
        self.bind("s4", "小工具開發")
        self.report("s4", [(T0, T0 + 2 * H, False)])
        preview = lambda **p: worklog.time_preview(self.store, {"start": at(T0 + 30 * M), "minutes": 30, **p})["overlaps"]   # noqa: E731
        self.assertEqual(preview(key="PROJ-1"), [{"label": "PROJ-1", "minutes": 15}])
        self.assertEqual(preview(key="PROJ-3"), [])
        self.assertEqual(preview(key="", item="小工具開發"), [{"label": "小工具開發", "minutes": 30}])
        self.assertEqual(preview(key="", item="會議"), [])

    def test_the_preview_finds_a_work_item_whatever_its_case_and_says_what_add_takes(self):
        self.bind("s4", "Infra")
        self.report("s4", [(T0, T0 + 2 * H, False)])
        p = {"key": "", "item": "infra", "start": at(T0 + 30 * M), "minutes": 30}
        self.assertEqual(worklog.time_preview(self.store, p)["overlaps"], [{"label": "Infra", "minutes": 30}])
        before = self.store.item_work(self.store.current_sprint())[0]["seconds"]
        worklog.time_add(self.store, {**p, "kind": "開發"})
        self.assertEqual(self.store.segments["manual"][-1]["item"], "Infra")
        self.assertEqual(before - self.store.item_work(self.store.current_sprint())[0]["seconds"], 30 * M)

    def test_jira_is_asked_for_the_records_own_tickets_only(self):
        self.report("s1", [(T0, T0 + 2 * H, False)], {"PROJ-1": 100})
        self.assertEqual(autopush.touched(self.store, self.rec("PROJ-2", T0, 60)), ["PROJ-2"])
        self.assertEqual(autopush.touched(self.store, self.rec(None, T0, 60, kind="會議", sprint="Sprint7", item="會議")), [])
        self.assertEqual(autopush.touched(self.store, old_mark(self.rec("PROJ-2", T0, 60))), ["PROJ-2", "PROJ-1"])


if __name__ == "__main__":
    import unittest
    unittest.main()
