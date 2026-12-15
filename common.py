"""Helpers every sprint command shares: Jira access, the payload's session, the target sprint."""
import math
import os
import re
from datetime import date

from jira import TICKET_FIELDS, Jira, JiraError, parse_issue
import review
from store import KEY_RE

FIELD_RE = re.compile(r"customfield_[0-9]+")
# What a payload field must be when it is there at all (None counts as absent). The same name
# means the same thing in every action, so one table covers them.
TEXT, NUMBER, OBJECT, LIST = "文字", "數字", "物件", "清單"
FIELD_KINDS = {"key": TEXT, "input": TEXT, "label": TEXT, "name": TEXT, "goal": TEXT, "start": TEXT, "end": TEXT, "sid": TEXT,
               "notes": TEXT, "note": TEXT, "kind": TEXT, "summary": TEXT, "cwd": TEXT,
               "now": NUMBER, "shares": OBJECT, "session": OBJECT, "sessions": LIST, "segments": LIST, "keys": LIST}
KIND_OF = {TEXT: str, NUMBER: (int, float), OBJECT: dict, LIST: list}
MAX_EPOCH = 1e11   # the year 5138: far past any clock, well inside what a date can hold


def check_payload(p):
    """Refuse a payload whose fields are of the wrong kind, in words the panel can show: the
    handlers then never meet a list where they expect text."""
    if not isinstance(p, dict):
        raise ValueError("輸入要是 JSON 物件")
    for name, kind in FIELD_KINDS.items():
        v = p.get(name)
        if v is None:
            continue
        if not isinstance(v, KIND_OF[kind]) or isinstance(v, bool) or (kind == NUMBER and not math.isfinite(v)):
            raise ValueError(f"{name} 要是{kind}")
    if p.get("now") is not None and not 0 < p["now"] < MAX_EPOCH:
        raise ValueError("now 要是 epoch 秒")
    # A session's id, a manual entry's, a Jira transition's: text, or a number Jira handed out.
    if isinstance(p.get("id"), (list, dict, bool)):
        raise ValueError("id 要是文字或數字")
    if "session" in p and p["session"] is not None:
        check_payload(p["session"])
    for s in p.get("sessions") or []:
        check_payload(s)
    for seg in p.get("segments") or []:
        if not isinstance(seg, dict) or not all(isinstance(seg.get(k), (int, float)) and not isinstance(seg.get(k), bool) for k in ("start", "end")):
            raise ValueError("segments 的每一段要有數字的 start 與 end")


def known_key(store, key):
    """A key that may go into a Jira write: the exact form of an issue key, of a ticket the plugin
    already holds. Nothing else is ever put into a request path."""
    if not isinstance(key, str) or not KEY_RE.fullmatch(key):
        raise ValueError("單號格式不對（要像 PROJ-12）")
    if key not in store.tickets:
        raise ValueError(f"不認得 {key}：先把它加進 sprint")
    return key


def jira_field(store, name, label, required=False):
    """The Jira field id a setting names: customfield_<digits> only, so a write can never land on
    summary or assignee. Empty is allowed unless `required`."""
    value = str(store.config.get(name) or "").strip()
    if not value and not required:
        return ""
    if not FIELD_RE.fullmatch(value):
        raise ValueError(f"設定的「{label}」要是 customfield_<數字>（例如 customfield_10016）")
    return value


# Jira's actual hours this far over the hours worked here were written there by hand (the hours
# written from here are rounded to 0.01): the panel says so, and nothing written from here replaces them.
JIRA_AHEAD_HOURS = 0.25


# What the hours write (tickets.hours_push, autopush) and the panel go by. Here, below both, so
# autopush needs nothing from tickets (which imports the panel, which imports autopush).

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
    return jira_hours is not None and round(jira_hours - hours, 2) >= JIRA_AHEAD_HOURS


def hours_field(store):
    """The actual-hours field to read back with a ticket, or '': a setting that is not a field id is
    not read (a sync must not fail over an optional field; writing it says what is wrong)."""
    try:
        return jira_field(store, "actualHoursField", "實際時數欄位")
    except ValueError:
        return ""


def ticket_fields(points, hours):
    return TICKET_FIELDS + [points] + ([hours] if hours else [])


def search_tickets(store, j, jql, points):
    """Search with the actual-hours field; when Jira refuses that (400), once more without it.
    Returns (issues, the hours field the answers were asked for)."""
    hours = hours_field(store)
    try:
        return j.search(jql, ticket_fields(points, hours)), hours
    except JiraError as e:
        if e.code != 400 or not hours:
            raise
    return j.search(jql, ticket_fields(points, "")), ""


def read_issue(store, j, key, points):
    """One ticket, with the actual-hours field; when Jira refuses that (400), once more without it,
    so a field it will not give never makes a ticket look gone. Returns (issue, hours field asked for)."""
    hours = hours_field(store)
    try:
        return j.issue(key, ticket_fields(points, hours)), hours
    except JiraError as e:
        if e.code != 400 or not hours:
            raise
    return j.issue(key, ticket_fields(points, "")), ""


def dry_run():
    """cubi's offline renders (CUBI_RENDER) on the user's real data: draw, but change nothing,
    here or in Jira. With test data (CUBI_SPRINT_DIR) a render may write as usual."""
    return bool(os.environ.get("CUBI_RENDER")) and not os.environ.get("CUBI_SPRINT_DIR")


def jira(store):
    if dry_run():
        raise JiraError("離線渲染不連 Jira")
    return Jira(store.config["site"], store.config["netrc"])


# How many tickets a search did not return are asked for one by one in a single call: from the
# panel, and from a hook (the session card and its 同步 button), which has 20 seconds in all.
CONFIRM_PANEL, CONFIRM_HOOK = 20, 3


def fetch_tickets(store, keys, confirm=CONFIRM_PANEL):
    """Refresh these tickets from Jira; local fields (notes, doneAt, starred) are kept.

    Jira's search leaves out a key it cannot find (deleted, or not visible to this account)
    without a word, so each key the search did not return is asked for by itself: a 404 marks the
    ticket notFound, whether or not it was ever read before; an answer refreshes it (the search
    index was only behind). At most `confirm` of them per call; the rest wait for the next one.
    A ticket marked notFound is not asked about again by a sync (adding it again does)."""
    if not keys:
        return
    if not all(isinstance(k, str) and KEY_RE.fullmatch(k) for k in keys):
        raise ValueError("單號格式不對（要像 PROJ-12）")
    field = jira_field(store, "pointsField", "估點欄位", required=True)
    j = jira(store)
    try:
        issues, hours = search_tickets(store, j, f"key in ({','.join(keys)})", field)
    except JiraError as e:
        if e.code != 400:
            raise
        issues, hours = [], ""   # a search that refuses the whole list: every key is then asked for by itself
    seen = set()
    for issue in issues:
        apply_issue(store, parse_issue(issue, field, hours))
        seen.add(issue["key"])
    for key in [k for k in keys if k not in seen][:confirm]:
        try:
            issue, asked = read_issue(store, j, key, field)
            apply_issue(store, parse_issue(issue, field, asked))
        except JiraError as e:
            if e.code not in (400, 404):
                raise
            not_found(store, key)


def not_found(store, key):
    """Jira does not know this ticket (any more): it stays where it is, marked, and nothing waits
    to be written to it."""
    t = store.ticket(key)
    t["notFound"] = True
    t.pop("hoursPush", None)


FIELD_REFUSED = "cannot be set"


def field_refused(error, field, what):
    """Jira's answer to writing a field the ticket's screen does not have ("Field 'customfield_…'
    cannot be set. It is not on the appropriate screen, or unknown."), in words; the original
    after it. Any other error comes back as it is."""
    if error.code == 400 and field in str(error) and FIELD_REFUSED in str(error):
        return JiraError(f"這張單在 Jira 上不能寫{what}：它的專案或單的類型沒有這個欄位（{field}），或欄位不在編輯畫面上。原始錯誤：{error}", error.code)
    return error


def apply_issue(store, parsed):
    t = store.ticket(parsed["key"])
    was_done = t.get("done")
    t.update({k: parsed[k] for k in ("summary", "status", "statusCategory", "done", "resolutionDate")})
    t.pop("notFound", None)
    # Read again on every refresh; an answer without it leaves nothing stale behind.
    if parsed.get("owner") is None:
        t.pop("owner", None)
    else:
        t["owner"] = parsed["owner"]
    if parsed["estimate"] is not None:
        t["estimate"] = parsed["estimate"]
    # Read again on every refresh like the owner: what this answer did not give is not kept.
    if parsed.get("jiraHours") is None:
        t.pop("jiraHours", None)
    else:
        t["jiraHours"] = parsed["jiraHours"]
    if parsed["done"] and not was_done and not t.get("doneAt"):
        t["doneAt"] = parsed["resolutionDate"] or date.today().isoformat()
    if not parsed["done"]:
        t["doneAt"] = None


def session_of(p):
    return p.get("session") or p


def target_sprint(store, p):
    """The sprint the payload names, else the current one; a name that does not exist is an error,
    never silently the current sprint."""
    if p.get("label"):
        s = store.sprint(p["label"])
        if not s:
            raise ValueError(f"沒有 sprint「{p['label']}」")
        return s
    s = store.current_sprint()
    if not s:
        raise ValueError("先建一個 sprint")
    return s


pts = review.pts


def rows_for(store, sprint):
    since, until = review.sprint_range(sprint)
    return review.ticket_rows(sprint, store.tickets, store.hours_by_key(since, until), store.hours_per_point(), store.hours_by_key())


# ---------- session hook ----------
