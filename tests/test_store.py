import tempfile
import unittest
from datetime import datetime

from store import Store


def session(sid="s1", name="PROJ-12 範例工單", cwd="/tmp", segments=()):
    return {"id": sid, "name": name, "cwd": cwd, "agent": "claude-code", "segments": list(segments)}


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(self.dir.name)
        self.store.config["projectKey"] = "PROJ"
        self.store.config["site"] = "jira.example"

    def tearDown(self):
        self.store.save()   # releases the directory lock
        self.dir.cleanup()

    def test_extracts_project_keys_once_in_order(self):
        keys = self.store.extract_keys("PROJ-12 與 proj-7 一起做", "feature/PROJ-12-login", "/Users/me/OTHER-3")
        self.assertEqual(keys, ["PROJ-12", "PROJ-7"])

    def test_binding_merges_auto_manual_and_removed(self):
        rec = self.store.binding(session(name="PROJ-12 PROJ-13"))
        self.assertEqual(self.store.bound_keys(rec), ["PROJ-12", "PROJ-13"])
        self.store.unbind("s1", "PROJ-13")          # an auto key: remembered as removed
        self.store.bind("s1", "PROJ-20")            # a manual key
        rec = self.store.binding(session(name="PROJ-12 PROJ-13"))
        self.assertEqual(self.store.bound_keys(rec), ["PROJ-12", "PROJ-20"])
        self.store.bind("s1", "PROJ-13")            # bound again by hand: no longer removed
        self.assertEqual(self.store.bound_keys(self.store.binding(session(name="PROJ-12 PROJ-13"))), ["PROJ-12", "PROJ-13", "PROJ-20"])

    def test_shares_default_to_equal_parts(self):
        rec = self.store.binding(session(name="PROJ-1 PROJ-2 PROJ-3"))
        self.assertEqual(self.store.shares(rec), {"PROJ-1": 33.33, "PROJ-2": 33.33, "PROJ-3": 33.33})
        self.store.set_shares("s1", {"PROJ-1": 70, "PROJ-2": 30, "PROJ-3": 0})
        # Not every key covered (PROJ-3 is 0): back to equal parts rather than a lopsided split.
        self.assertEqual(self.store.shares(self.store.binding(session(name="PROJ-1 PROJ-2 PROJ-3"))), {"PROJ-1": 33.33, "PROJ-2": 33.33, "PROJ-3": 33.33})
        self.store.set_shares("s1", {"PROJ-1": 70, "PROJ-2": 20, "PROJ-3": 10})
        self.assertEqual(self.store.shares(self.store.binding(session(name="PROJ-1 PROJ-2 PROJ-3"))), {"PROJ-1": 70.0, "PROJ-2": 20.0, "PROJ-3": 10.0})

    def test_hours_split_by_shares_and_manual_entries_count_whole(self):
        s = session(name="PROJ-1 PROJ-2", segments=[{"start": 1000, "end": 4600, "open": False}, {"start": 5000, "end": 5300, "open": True}])
        rec = self.store.binding(s)
        self.store.record_segments(s, self.store.shares(rec))
        self.store.add_manual("PROJ-1", 9000, 60, kind="會議", note="需求討論", calendar=True)
        hours = self.store.hours_by_key()
        self.assertAlmostEqual(hours["PROJ-1"]["session"], 3900 * 0.5, places=0)
        self.assertAlmostEqual(hours["PROJ-2"]["session"], 3900 * 0.5, places=0)
        self.assertEqual(hours["PROJ-1"]["manual"], 3600)
        self.assertEqual(hours["PROJ-1"]["meeting"], 3600)
        self.assertAlmostEqual(hours["PROJ-1"]["total"], 1950 + 3600, places=0)
        self.assertEqual({k: round(v) for k, v in hours["PROJ-1"]["kinds"].items()}, {"Session": 1950, "會議": 3600})
        # A window cuts the stretches, not the entries' existence.
        self.assertAlmostEqual(self.store.hours_by_key(since=2800, until=4600)["PROJ-1"]["session"], 900, places=0)

    def test_entries_add_up_to_the_manual_hours_they_list(self):
        s = session(name="PROJ-1", segments=[{"start": 10_000, "end": 13_600, "open": False}])
        self.store.record_segments(s, self.store.shares(self.store.binding(s)))
        timer = self.store.add_manual("PROJ-1", 10_000, 60, kind="計時")      # all inside its own session's stretch
        timer["session"] = "s1"
        self.store.add_manual("PROJ-1", 50_000, 120, kind="會議", note="跨邊界")  # the window ends halfway
        self.store.add_manual("PROJ-1", 90_000, 60, kind="會議", note="窗外")
        h = self.store.hours_by_key(since=0, until=53_600)["PROJ-1"]
        # Batch 36: the timer counts whole and its session's stretch gives way to it.
        self.assertEqual([(e["kind"], e["note"], e["seconds"]) for e in h["entries"]], [("計時", "", 3600.0), ("會議", "跨邊界", 3600.0)])
        self.assertEqual(h["session"], 0.0)
        self.assertEqual(sum(e["seconds"] for e in h["entries"]), h["manual"])

    def test_open_stretch_grows_and_keeps_its_first_shares(self):
        s = session(name="PROJ-1", segments=[{"start": 100, "end": 200, "open": True}])
        self.store.record_segments(s, {"PROJ-1": 100.0})
        s2 = session(name="PROJ-1 PROJ-2", segments=[{"start": 100, "end": 900, "open": True}])
        self.store.record_segments(s2, {"PROJ-1": 50.0, "PROJ-2": 50.0})
        seg = self.store.segments["sessions"]["s1"]["100"]
        self.assertEqual((seg["end"], seg["shares"]), (900, {"PROJ-1": 100.0}))
        self.store.set_shares("s1", {"PROJ-1": 50, "PROJ-2": 50}, since=0)   # apply to the sprint: rewrites
        self.assertEqual(self.store.segments["sessions"]["s1"]["100"]["shares"], {})  # s1 now has no binding record keys → empty
        self.store.bind("s1", "PROJ-1")
        self.store.bind("s1", "PROJ-2")
        self.store.set_shares("s1", {"PROJ-1": 50, "PROJ-2": 50}, since=0)
        self.assertEqual(self.store.segments["sessions"]["s1"]["100"]["shares"], {"PROJ-1": 50.0, "PROJ-2": 50.0})

    def test_calendar_entries_skip_open_short_old_and_unbound(self):
        now = 100_000.0
        s = session(name="PROJ-1 登入", segments=[
            {"start": 90_000, "end": 93_600, "open": False},     # good
            {"start": 94_000, "end": 94_030, "open": False},     # 30 s: too short
            {"start": 95_000, "end": 99_000, "open": True},      # still running
            {"start": 1_000, "end": 2_000, "open": False},       # too old
        ])
        self.store.record_segments(s, self.store.shares(self.store.binding(s)))
        unbound = session(sid="s2", name="沒單號", segments=[{"start": 90_000, "end": 93_600, "open": False}])
        self.store.record_segments(unbound, {})
        self.store.add_manual("PROJ-1", 96_000, 30, kind="會議", note="站會", calendar=True)
        self.store.add_manual("PROJ-1", 97_000, 30, kind="開發", note="", calendar=False)
        entries = self.store.calendar_entries(now, window=10_000)
        # Manual entries first, then stretches newest first; the name does not repeat the key.
        self.assertEqual([e["marker"] for e in entries], [f"sprint:manual:{self.store.segments['manual'][0]['id']}", "sprint:s1:90000"])
        self.assertEqual(entries[0]["title"], "PROJ-1 站會（會議）")
        self.assertEqual(entries[1]["title"], "PROJ-1 登入")
        self.assertEqual(entries[1]["notes"], "https://jira.example/browse/PROJ-1")

    def test_work_without_a_ticket_belongs_to_its_sprint_not_to_any_key(self):
        e = self.store.add_manual(None, 96_000, 30, kind="會議", note="異常 SOP 會議", calendar=True, sprint="Sprint7", counted=False)
        self.store.add_manual(None, 96_000, 30, kind="其他", note="別的 sprint", sprint="Sprint6")
        self.assertEqual((e["sprint"], e["counted"]), ("Sprint7", False))
        self.assertEqual([m["note"] for m in self.store.other_work("Sprint7")], ["異常 SOP 會議"])
        self.assertEqual(self.store.hours_by_key(), {})
        entries = self.store.calendar_entries(100_000.0, window=10_000)
        self.assertEqual([(x["title"], x["notes"]) for x in entries], [("異常 SOP 會議（會議）", "")])

    def test_manual_entries_are_validated(self):
        with self.assertRaises(ValueError):
            self.store.add_manual("PROJ-1", 1000, 0)
        with self.assertRaises(ValueError):
            self.store.add_manual("PROJ-1", 1000, 25 * 60)
        with self.assertRaises(ValueError):
            self.store.add_manual("PROJ-1", 1000, None)
        with self.assertRaises(ValueError):
            self.store.new_sprint("../x")
        self.assertEqual(self.store.add_manual("PROJ-1", 1000, "90")["end"], 1000 + 90 * 60)

    def test_lower_case_project_key_still_binds(self):
        self.store.config["projectKey"] = "proj"
        self.assertEqual(self.store.extract_keys("proj-3 與 PROJ-4"), ["PROJ-3", "PROJ-4"])

    def test_several_projects(self):
        self.store.config["projectKey"] = "PROJ, ops,QA"
        self.assertEqual(self.store.project_keys(), ["PROJ", "OPS", "QA"])
        self.assertEqual(self.store.extract_keys("PROJ-1 OPS-22 QA-3 OTHER-9"), ["PROJ-1", "OPS-22", "QA-3"])
        self.store.new_sprint("Sprint7")
        self.store.add_to_sprint("Sprint7", "PROJ-1")
        self.store.add_to_sprint("Sprint7", "OPS-22")
        self.store.set_sprint_keys("Sprint7", ["QA-3", "QA-3", "OPS-22"])
        self.assertEqual(self.store.sprint("Sprint7")["keys"], ["QA-3", "OPS-22"])
        self.assertEqual(self.store.hours_per_point(), 8.0)
        self.store.config["hoursPerPoint"] = "6"
        self.assertEqual(self.store.hours_per_point(), 6.0)

    def test_broken_file_is_set_aside_not_overwritten(self):
        self.store.save()
        with open(self.store.root / "tickets.json", "w") as f:
            f.write("{not json")
        again = Store(self.dir.name)
        self.assertEqual(again.tickets, {})
        self.assertTrue(any(p.name.startswith("tickets.json.bad-") for p in again.root.iterdir()))
        again.save()
        self.assertTrue(any(p.name.startswith("tickets.json.bad-") for p in again.root.iterdir()))

    def test_save_and_reload_round_trip(self):
        self.store.new_sprint("Sprint7", "Sprint 7", "2026-11-03", "2026-11-14", "目標")
        self.store.add_to_sprint("Sprint7", "PROJ-1")
        self.store.ticket("PROJ-1")["notes"] = "備註"
        self.store.save()
        again = Store(self.dir.name)
        self.addCleanup(again.close)
        self.assertEqual(again.sprints["current"], "Sprint7")
        self.assertEqual(again.sprint("Sprint7")["keys"], ["PROJ-1"])
        self.assertEqual(again.tickets["PROJ-1"]["notes"], "備註")
        self.assertEqual(again.config["site"], "jira.example")



class TimerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(self.dir.name)
        self.store.config["projectKey"] = "PROJ"

    def tearDown(self):
        self.store.save()
        self.dir.cleanup()

    def start(self, sid, shares, now):
        for k in shares:
            self.store.bind(sid, k)
        self.store.set_shares(sid, shares)
        self.store.timer_start(sid, now)

    def test_stopping_splits_over_what_is_bound_then(self):
        self.start("s1", {"PROJ-1": 50.0, "PROJ-2": 50.0}, 1000)
        self.store.unbind("s1", "PROJ-1")
        self.store.unbind("s1", "PROJ-2")
        self.store.bind("s1", "PROJ-2")                                # unbound by mistake, bound again
        entry, _ = self.store.timer_stop("s1", 1000 + 3600)
        self.assertEqual(entry["shares"], {"PROJ-2": 100.0})
        self.start("s1", {"PROJ-2": 100.0}, 9000)
        self.store.unbind("s1", "PROJ-2")
        self.assertEqual(self.store.timer_stop("s1", 9000 + 3600), (None, "單號和工作項目都解除了，沒有記"))

    def test_start_stop_books_a_manual_stretch_split_by_shares(self):
        from store import TIMER_KIND
        self.start("s1", {"PROJ-1": 75.0, "PROJ-2": 25.0}, 1000)
        self.store.timer_start("s1", 2000)                             # already running: unchanged
        self.assertEqual(self.store.timer("s1")["start"], 1000)
        entry, note = self.store.timer_stop("s1", 1000 + 3600)
        self.assertEqual((entry["kind"], entry["calendar"], entry["session"], note), (TIMER_KIND, True, "s1", ""))
        hours = self.store.hours_by_key()
        self.assertEqual((hours["PROJ-1"]["manual"], hours["PROJ-2"]["manual"]), (2700.0, 900.0))
        self.assertIsNone(self.store.timer("s1"))
        self.assertEqual(self.store.timer_stop("s1", 9999), (None, "沒有在計時"))
        with self.assertRaises(ValueError):
            self.store.timer_start("s2", 0)                            # nothing bound

    def test_short_dropped_and_overnight_cut_at_a_day(self):
        self.start("s1", {"PROJ-1": 100.0}, 0)
        self.assertEqual(self.store.timer_stop("s1", 59), (None, "不到 1 分鐘，沒有記"))
        self.start("s1", {"PROJ-1": 100.0}, 0)
        entry, note = self.store.timer_stop("s1", 30 * 3600)
        self.assertEqual((entry["end"], note), (24 * 3600, "超過 24 小時，只記 24 小時"))

    def test_timer_overlapping_its_own_session_counts_once(self):
        s = {"id": "s1", "name": "PROJ-1", "cwd": None, "segments": [{"start": 1000, "end": 2800, "open": False}]}
        self.store.record_segments(s, {"PROJ-1": 100.0})
        self.start("s1", {"PROJ-1": 100.0}, 2000)
        self.store.timer_stop("s1", 5600)                               # 2000–5600, of which 2000–2800 the session saw
        h = self.store.hours_by_key()["PROJ-1"]
        # 1000–5600 once; batch 36: the timer whole, the session's stretch without its minutes.
        self.assertEqual((h["session"], h["manual"], h["total"]), (1000.0, 3600.0, 4600.0))
        # Another session's stretch over the same minutes gives way too; the timer is not cut.
        self.store.record_segments({"id": "s2", "segments": [{"start": 3000, "end": 4000, "open": False}]}, {"PROJ-1": 100.0})
        h = self.store.hours_by_key()["PROJ-1"]
        self.assertEqual((h["session"], h["manual"]), (1000.0, 3600.0))

    def test_orphan_timer_stops_at_the_sessions_last_activity(self):
        from store import ORPHAN_AFTER
        self.store.record_segments({"id": "gone", "segments": [{"start": 100, "end": 4000, "open": False}]}, {"PROJ-1": 100.0})
        self.start("gone", {"PROJ-1": 100.0}, 1000)
        self.start("live", {"PROJ-2": 100.0}, 1000)
        # Still reported, or missing for less than the grace: nothing stops (a cubi restart).
        self.assertEqual(self.store.stop_orphan_timers({"gone", "live"}, 5000), [])
        self.assertEqual(self.store.stop_orphan_timers({"live"}, 5000 + ORPHAN_AFTER - 1), [])
        stopped = self.store.stop_orphan_timers({"live"}, 5000 + ORPHAN_AFTER)
        # Last seen at 5000 (a meeting with the session idle but open), later than its last stretch at 4000.
        self.assertEqual([(sid, e["start"], e["end"]) for sid, e in stopped], [("gone", 1000, 5000)])
        self.assertIsNotNone(self.store.timer("live"))

    def test_session_seconds_counts_its_own_stretches_and_timers_once(self):
        self.store.record_segments({"id": "s1", "segments": [{"start": 0, "end": 1000, "open": False}]}, {"PROJ-1": 100.0})
        self.store.record_segments({"id": "s2", "segments": [{"start": 0, "end": 5000, "open": False}]}, {"PROJ-1": 100.0})
        self.start("s1", {"PROJ-1": 100.0}, 500)
        self.store.timer_stop("s1", 2500)                                  # 500–2500, 500–1000 already s1's
        self.store.add_manual("PROJ-1", 0, 30, "會議")                      # not this session's, but it covers 0–1800
        # Batch 36: s1's own 0–1000 gives way to the meeting and its timer; the timer counts whole.
        self.assertEqual(self.store.session_seconds("s1"), 2000.0)
        self.assertEqual(self.store.session_seconds("s1", since=2000), 500.0)

    def test_a_session_claude_code_still_lists_is_not_an_orphan(self):
        from store import ORPHAN_AFTER
        self.start("idle", {"PROJ-1": 100.0}, 1000)          # never seen by a tick (cubi restarted)
        self.assertEqual(self.store.stop_orphan_timers(set(), 1000 + ORPHAN_AFTER + 1, still_open={"idle"}), [])
        self.assertIsNotNone(self.store.timer("idle"))

    def test_calendar_does_not_show_a_stretch_twice_inside_its_own_timer(self):
        self.store.record_segments({"id": "s1", "name": "PROJ-1", "segments": [{"start": 1000, "end": 3400, "open": False},
                                                                             {"start": 5000, "end": 9000, "open": False}]}, {"PROJ-1": 100.0})
        self.start("s1", {"PROJ-1": 100.0}, 1000)
        self.store.timer_stop("s1", 4600)
        entries = self.store.calendar_entries(9000, window=10_000)
        spans = sorted((e["start"], e["end"]) for e in entries)
        self.assertEqual(spans, [(1000, 4600), (5000, 9000)])           # 1000–3400 folded into the timer's event
        timer_event = next(e for e in entries if e["marker"].startswith("sprint:manual:"))
        self.assertEqual(timer_event["title"], "PROJ-1 （計時）".replace("  ", " "))

    def test_orphan_reason_goes_to_notes_not_title(self):
        from store import ORPHAN_AFTER
        self.start("gone", {"PROJ-1": 100.0}, 1000)
        self.store.stop_orphan_timers(set(), 1000 + 3600)                 # seen at start only → stops at start? no: seen=1000
        self.start("gone2", {"PROJ-1": 100.0}, 1000)
        self.store.stop_orphan_timers({"gone2"}, 5000)                     # seen at 5000
        self.store.stop_orphan_timers(set(), 5000 + ORPHAN_AFTER)
        e = next(x for x in self.store.calendar_entries(9000, window=10_000) if x["marker"].startswith("sprint:manual:"))
        self.assertNotIn("自動停止", e["title"])
        self.assertTrue(e["notes"].startswith("session 結束，自動停止"))

    def test_session_seconds_by_ticket_share(self):
        self.store.record_segments({"id": "s1", "segments": [{"start": 0, "end": 1000, "open": False}]}, {"PROJ-1": 50.0, "PROJ-2": 50.0})
        self.assertEqual(self.store.session_seconds("s1", key="PROJ-1"), 500.0)
        self.assertEqual(self.store.session_seconds("s1"), 1000.0)

    def test_calendar_clips_a_stretch_that_straddles_its_timer(self):
        from store import subtract
        self.assertEqual(subtract((0, 100), [(10, 20), (50, 200)]), [(0, 10), (20, 50)])
        self.assertEqual(subtract((0, 100), []), [(0, 100)])
        # 9:50 the session gets busy, 10:00 ▶, 10:40 it goes quiet, 11:00 ⏸.
        self.store.record_segments({"id": "s1", "name": "PROJ-1", "segments": [{"start": 35400, "end": 38400, "open": False}]}, {"PROJ-1": 100.0})
        self.start("s1", {"PROJ-1": 100.0}, 36000)
        self.store.timer_stop("s1", 39600)
        spans = sorted((e["start"], e["end"], e["marker"]) for e in self.store.calendar_entries(40000, window=10_000))
        self.assertEqual([(a, b) for a, b, _ in spans], [(35400, 36000), (36000, 39600)])
        self.assertEqual(spans[0][2], "sprint:s1:35400")

    def test_calendar_holds_back_stretches_inside_a_running_timer(self):
        # ▶ at 36000; the session works 35400–38400 and 39000–39300 while the timer is still running.
        self.store.record_segments({"id": "s1", "name": "PROJ-1", "segments": [{"start": 35400, "end": 38400, "open": False},
                                                                             {"start": 39000, "end": 39300, "open": False}]}, {"PROJ-1": 100.0})
        self.start("s1", {"PROJ-1": 100.0}, 36000)
        running = sorted((e["start"], e["end"], e["marker"]) for e in self.store.calendar_entries(39600, window=10_000))
        self.assertEqual(running, [(35400, 36000, "sprint:s1:35400")])
        self.store.timer_stop("s1", 39600)
        stopped = sorted((e["start"], e["end"], e["marker"]) for e in self.store.calendar_entries(40000, window=10_000))
        self.assertEqual([(a, b) for a, b, _ in stopped], [(35400, 36000), (36000, 39600)])
        self.assertEqual(stopped[0][2], running[0][2])                     # same piece, same marker: cubi writes it once

    def test_calendar_sends_stretches_past_a_forgotten_timers_24_hours(self):
        from store import MAX_ENTRY
        self.start("s1", {"PROJ-1": 100.0}, 0)
        self.store.record_segments({"id": "s1", "name": "PROJ-1", "segments": [{"start": MAX_ENTRY + 600, "end": MAX_ENTRY + 4200, "open": False}]}, {"PROJ-1": 100.0})
        spans = [(e["start"], e["end"]) for e in self.store.calendar_entries(MAX_ENTRY + 5000)]
        self.assertEqual(spans, [(MAX_ENTRY + 600, MAX_ENTRY + 4200)])  # past the 24 h the timer will book

    def test_remaining_and_tone(self):
        from store import remaining_seconds, tone_for
        self.assertIsNone(remaining_seconds(None, 100, 8))
        self.assertIsNone(remaining_seconds(0, 100, 8))
        self.assertEqual(remaining_seconds(1, 3600, 8), 7 * 3600)
        budget = 8 * 3600
        self.assertEqual([tone_for(budget * f, budget) for f in (0.9, 0.5, 0.21, 0.2, 0, -0.1)], ["good", "warning", "warning", "danger", "danger", "danger"])
        self.assertIsNone(tone_for(None, budget))


if __name__ == "__main__":
    unittest.main()
