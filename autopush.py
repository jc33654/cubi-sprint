"""Writing the hours worked on a ticket to Jira on its own (F7): actions that book or change
hours only note the ticket as waiting; tick writes a few of them each minute, without holding the
data lock while Jira is asked."""
import time

import common
from jira import Jira, JiraError
from tickets import jira_ahead, jira_hours_now, worked_hours

REQUEST_TIMEOUT = 5      # seconds Jira gets per ticket
PER_TICK = 3             # tickets written in one tick at most
BUDGET = 10              # seconds after which no further ticket is started (worst case 15 s; hooks are killed at 20)
# Answers that will not get better by asking again: no permission, no such field, no such ticket.
FINAL = (400, 401, 403, 404)


def field(store):
    """The actual-hours field when writing on its own is switched on and set up, else ''."""
    if not store.config.get("autoPushHours"):
        return ""
    try:
        return common.jira_field(store, "actualHoursField", "實際時數欄位")
    except ValueError:
        return ""


def queue(store, keys, now=None):
    """Note these tickets as waiting to have their hours written. A ticket waits once however
    often it is noted; noting it again after a refusal lets it be tried again (there is new work
    on it). Nothing happens while the feature is off."""
    if not field(store):
        return
    for key in keys:
        if key in store.tickets:
            waiting = store.tickets[key].get("hoursPush") or {}
            store.tickets[key]["hoursPush"] = {"since": waiting.get("since") if waiting.get("pending") else (now or time.time()), "pending": True}


def keys_of(entry):
    """The tickets a manual stretch counts for."""
    return list(entry.get("shares") or ([entry["key"]] if entry.get("key") else []))


def touched(store, entry):
    """The tickets whose hours a manual stretch moves: its own, and, when session stretches give
    way to it (`overSession`), the tickets of every session stretch over its minutes."""
    keys = keys_of(entry)
    if entry.get("overSession"):
        for sess in store.segments["sessions"].values():
            for start, seg in sess.items():
                if float(start) < entry["end"] and seg["end"] > entry["start"]:
                    keys += [k for k in (seg.get("shares") or {}) if k not in keys]
    return keys


def waiting(store):
    return sorted((k for k, t in store.tickets.items() if (t.get("hoursPush") or {}).get("pending")),
                  key=lambda k: (store.tickets[k]["hoursPush"].get("since") or 0, k))


def status(store):
    """For the panel: which tickets still wait, what went wrong last for those that failed, and the
    ones held because Jira has more than was worked here (`held`: key, Jira's hours, the hours here).
    A held ticket waits for the user: hours booked on it, 重試 (retry: read again, held again while
    Jira still has more) or the button (writes over it once the user agrees)."""
    marks = {k: t["hoursPush"] for k, t in store.tickets.items() if t.get("hoursPush")}
    failed = sorted(((m.get("failedAt") or 0, k, m) for k, m in marks.items() if m.get("error")), reverse=True)
    return {"on": bool(field(store)), "pending": waiting(store),
            "stopped": sorted(k for k, m in marks.items() if m.get("error") and not m.get("pending")),
            "error": f"{failed[0][1]}：{failed[0][2]['error']}" if failed else None,
            "held": [{"key": k, "jira": m["jira"], "hours": worked_hours(store, k)}
                     for k, m in sorted(marks.items()) if m.get("held") and not m.get("pending")]}


def retry(store, now=None):
    """Every ticket that was given up on waits again."""
    for key, t in store.tickets.items():
        mark = t.get("hoursPush")
        if mark and not mark.get("pending"):
            t["hoursPush"] = {"since": now or time.time(), "pending": True}


def push_waiting(store):
    """Write the hours of up to PER_TICK waiting tickets. Called at the end of tick: what tick did
    is saved first and the lock given up, Jira is asked, then the files are read again and only
    the tickets' waiting marks are touched. A hook killed half-way leaves a written ticket
    waiting; it is written again next time with the same number."""
    target, keys = field(store), waiting(store)[:PER_TICK]
    if not target or not keys or common.dry_run():
        return
    todo = [(key, worked_hours(store, key)) for key in keys]
    j = Jira(store.config["site"], store.config["netrc"], timeout=REQUEST_TIMEOUT)

    def write():
        started, results = time.monotonic(), {}

        def time_left():
            # Asked before every request (a ticket is two: read, then write): at worst BUDGET plus
            # one request's timeout, 10 + 5 = 15 s, inside the 20 s a hook gets.
            return time.monotonic() - started <= BUDGET
        for key, hours in todo:
            if not time_left():
                break
            try:
                seen, now = jira_hours_now(j, key, target)
                if not seen:
                    results[key] = ("unreadable", None)
                    continue
                if jira_ahead(now, hours):
                    results[key] = ("held", now)
                    continue
                if not time_left():
                    break
                j.set_field(key, target, hours)
                results[key] = ("written", hours)
            except JiraError as e:
                results[key] = ("error", common.field_refused(e, target, "實際時數"))
            except Exception as e:  # noqa: BLE001 — an answer that is not JSON (a proxy's page, a login form)…
                # Whatever goes wrong with one ticket is that ticket's, and worth another try:
                # tick's own work (the stretches it recorded, the calendar it returns) must not
                # fail because of it, nor the other tickets of this round.
                results[key] = ("error", JiraError(f"{type(e).__name__}: {e}"))
        return results
    results = store.away(write, save_first=True)
    # Applied to the files as read again after Jira was asked: nothing written meanwhile is lost.
    for key, (outcome, value) in results.items():
        ticket = store.tickets.get(key)
        if ticket is None:
            continue
        mark = ticket.get("hoursPush") or {"since": time.time()}
        if outcome == "written":
            ticket.pop("hoursPush", None)
            ticket["jiraHours"] = value
        elif outcome == "held":
            # Jira has more than was worked here, put in by hand: not written over. It waits for
            # the user (see status).
            ticket["jiraHours"] = value
            ticket["hoursPush"] = {"since": mark.get("since"), "pending": False, "held": True, "jira": value, "failedAt": time.time()}
        elif outcome == "unreadable":
            # Not read means not known: never written blind, and not asked again every minute.
            ticket["hoursPush"] = {**mark, "pending": False, "failedAt": time.time(),
                                   "error": "讀不到 Jira 上這張單的實際時數欄位（沒有權限，或欄位不在畫面上），所以沒有寫"}
        else:
            # A refusal stops the retries for this ticket (it is kept, with why, for the panel);
            # anything else — no connection, a timeout, Jira having a bad minute — is tried again.
            ticket["hoursPush"] = {**mark, "pending": value.code not in FINAL, "error": str(value), "failedAt": time.time()}
