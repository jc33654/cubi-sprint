"""Ticket actions: add to the sprint, local marks, Jira transitions, pushing the actual points."""
import math
import re
import unicodedata

import common
import review
from common import KEY_RE, apply_issue, fetch_tickets, field_refused, jira_field, known_key, target_sprint
from estimate_comment import ask_for, no_field_ask, refuse_while_sending
from jira import JiraError, parse_issue
from panel import panel_state
from reassign import HAND_ADDED, LET_BE, note

ESTIMATE = re.compile(r"[0-9]+(\.[0-9]+)?")


def ticket_add(store, p):
    keys = store.extract_keys(p.get("key", ""))
    if not keys:
        raise ValueError(f"不是 {store.config['projectKey']} 的單號")
    s = store.current_sprint()
    if not s:
        raise ValueError("先建一個 sprint")
    for key in keys:
        if key not in s["keys"]:
            note(s, HAND_ADDED, key)   # chosen by the user: not asked about if it is someone else's
        store.add_to_sprint(s["label"], key)
    fetch_tickets(store, keys)
    return panel_state(store, p)


# What ticket.update takes; anything else (an estimate, say) is refused rather than dropped.
TICKET_FIELDS_LOCAL = {"key", "notes", "starred", "session"}


def ticket_update(store, p):
    extra = sorted(set(p) - TICKET_FIELDS_LOCAL)
    if extra:
        raise ValueError(f"ticket.update 只收備註與星號，不收 {'、'.join(extra)}")
    t = store.tickets[known_key(store, p["key"])]
    if "notes" in p:
        t["notes"] = p["notes"]
    if "starred" in p:
        t["starred"] = p["starred"] is True
    return panel_state(store, p)


def ticket_transition(store, p):
    key = known_key(store, p["key"])
    j = common.jira(store)
    if not p.get("id"):
        return {"transitions": j.transitions(key)}
    j.transition(key, p["id"])
    fetch_tickets(store, [key])
    return panel_state(store, p)


def points_push(store, p):
    field = jira_field(store, "actualPointsField", "實際點數欄位")
    if not field:
        raise ValueError("設定裡沒有「實際點數欄位」，先只存本機")
    key = known_key(store, p["key"])
    # The ticket's own field: every hour ever worked on it, not just this sprint's (as `remaining`).
    actual = review.actual_points(store.hours_by_key().get(key, {}).get("total", 0.0), store.hours_per_point())
    if actual is None:
        raise ValueError("這張單還沒有投入時數")
    try:
        common.jira(store).set_field(key, field, actual)
    except JiraError as e:
        raise field_refused(e, field, "實際點數")
    return panel_state(store, p)


def parse_estimate(value):
    """What the panel's estimate field holds, as points: a number above zero, or None for an empty
    field (not estimated). Full-width digits count; a comma, a space inside, 1e3 or a zero do not
    (zero points already reads as "not estimated" everywhere: it may not be a second way to say it)."""
    wrong = ValueError("估點要是大於 0 的數字（例如 0.5、3）；清空代表未估點")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise wrong
    if isinstance(value, str):
        text = unicodedata.normalize("NFKC", value).strip()
        if not text:
            return None
        if not ESTIMATE.fullmatch(text):
            raise wrong
        value = float(text)
    if not math.isfinite(value) or value <= 0:
        raise wrong
    return float(value)


def estimate_set(store, p):
    """Write the ticket's estimate to Jira (`value` empty: clear it), then keep what was written.
    Jira is the truth: nothing is stored unless the write went through. The lock is not held
    while Jira is asked, and afterwards only this ticket is touched."""
    key = known_key(store, p["key"])
    field = jira_field(store, "pointsField", "估點欄位", required=True)
    value = parse_estimate(p.get("value"))
    j = common.jira(store)
    refuse_while_sending(store.tickets.get(key, {}).get("commentAsk"))
    mine = store.tickets.get(key, {}).get("estimateComment")

    def write():
        try:
            j.set_field(key, field, value)
        except JiraError as e:
            if e.code != 400 or value is None:
                raise
            return None, None, no_field_ask(j, key, field, e, mine)
        try:
            return common.read_issue(store, j, key, field), None, None
        except JiraError as e:   # written, but the read-back failed: the estimate still stands
            return None, str(e), None
    try:
        read, trouble, ask = store.away(write)
    except JiraError as e:
        raise field_refused(e, field, "估點")
    if ask:
        # No estimate field on this ticket: nothing is written until the user says so on the row.
        ask_for(store, key, value, ask)
        return panel_state(store, p)
    store.ticket(key).pop("commentAsk", None)
    store.ticket(key).pop("estimateVia", None)
    if read:
        issue, hours = read
        apply_issue(store, parse_issue(issue, field, hours))
    # The value just written, not what the read-back said: a cleared field comes back empty, and
    # an empty answer never clears the local estimate (common.apply_issue).
    store.ticket(key)["estimate"] = value
    # A person set the estimate: an AI suggestion for it has done its job, taken or not.
    store.ticket(key).pop("suggestion", None)
    state = panel_state(store, p)
    if trouble:
        state["warnings"] = state.get("warnings", []) + [f"估點已寫進 Jira，但回讀工單失敗：{trouble}"]
    return state


def worked_hours(store, key):
    """Every hour ever worked on the ticket (all sprints, sessions and manual stretches alike, the
    same total `remaining` counts from), to two decimals."""
    return round(store.hours_by_key().get(key, {}).get("total", 0.0) / 3600, 2)


def jira_hours_now(j, key, field):
    """What Jira holds in the actual-hours field right now: (True, hours) when the answer has the
    field (hours None when it is empty or not a number), (False, None) when it does not: not
    readable, which is not the same as empty."""
    f = (j.issue(key, [field]) or {}).get("fields") or {}
    if field not in f:
        return False, None
    value = f[field]
    return True, float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def jira_ahead(jira_hours, hours):
    """Jira has JIRA_AHEAD_HOURS or more over `hours`: put in by hand, not to be written over unasked.
    A threshold, not "more": hours here are rounded to 0.01, and that must never hold a ticket."""
    return jira_hours is not None and round(jira_hours - hours, 2) >= common.JIRA_AHEAD_HOURS


def hours_push(store, p):
    """Set the ticket's actual-hours field in Jira to the hours worked on it (pressing twice gives
    the same number). Jira's figure is read first: where it is well over the hours worked here (put
    in by hand), nothing is written unless `overwrite` is true, and the panel gets both numbers
    (`hoursAsk`) to ask first."""
    field = jira_field(store, "actualHoursField", "實際時數欄位")
    if not field:
        raise ValueError("設定裡沒有「實際時數欄位」")
    key = known_key(store, p["key"])
    hours = worked_hours(store, key)
    if hours <= 0:
        raise ValueError("這張單還沒有投入時數")
    overwrite = p.get("overwrite") is True
    j = common.jira(store)

    def write():
        if not overwrite:
            _, now = jira_hours_now(j, key, field)
            if jira_ahead(now, hours):
                return now
        j.set_field(key, field, hours)
        return None
    try:
        ahead = store.away(write)
    except JiraError as e:
        raise field_refused(e, field, "實際時數")
    ticket = store.ticket(key)
    if ahead is not None:
        ticket["jiraHours"] = ahead
        state = panel_state(store, p)
        state["hoursAsk"] = {"key": key, "jira": ahead, "hours": hours, "less": round(ahead - hours, 2)}
        return state
    # What Jira has now: the panel's mark and the automatic write go by it until the next sync.
    ticket["jiraHours"] = hours
    ticket.pop("hoursPush", None)
    return panel_state(store, p)


def ticket_remove(store, p):
    """Take one ticket out of the sprint (`label`, else the current one). Only the sprint's list
    changes: the ticket, the hours booked on it and what sessions are bound to it all stay, and
    adding it back brings its numbers back. Jira is not asked; a ticket that still carries the
    sprint's label there returns with the next sync."""
    return take_out(store, p, [p["key"]])


def tickets_remove(store, p):
    """Several at once (the tickets now someone else's): as ticket.remove, all or none."""
    keys = p.get("keys")
    if not keys:
        raise ValueError("keys 要列出要移出的單號")
    return take_out(store, p, keys)


def take_out(store, p, keys):
    s = target_sprint(store, p)
    for key in keys:
        if not isinstance(key, str) or not KEY_RE.fullmatch(key) or key not in s["keys"]:
            raise ValueError(f"{s['label']} 裡沒有這張單：{key}")
    since, until = review.sprint_range(s)
    hours = store.hours_by_key(since, until)
    worked = [(key, hours.get(key, {}).get("total", 0.0)) for key in dict.fromkeys(keys)]
    for key, _ in worked:
        s["keys"].remove(key)
    state = panel_state(store, p)
    notices = [f"{key} 在這一期有 {review.fmt_hours(sec)} 工時，移出後不算進這一期（紀錄還在，加回來就恢復）" for key, sec in worked if sec >= 60]
    if notices:
        state["notices"] = notices
    return state


def ticket_keep(store, p):
    """略過: a ticket now someone else's stays in the sprint and is not asked about again there."""
    s = target_sprint(store, p)
    key = p["key"]
    if not isinstance(key, str) or not KEY_RE.fullmatch(key) or key not in s["keys"]:
        raise ValueError(f"{s['label']} 裡沒有這張單")
    note(s, LET_BE, key)
    return panel_state(store, p)
