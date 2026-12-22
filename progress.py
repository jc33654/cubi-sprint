"""Where the user's own work on a ticket stands, beside Jira's status: a history of entries, each one of
the states listed in the settings (等確認, code review…) and a line on it. The row shows the newest;
a clear (state "") empties the row and stays in the history. Kept on this computer only; Jira never
sees it."""
import math
import time

from common import known_key
from panel import panel_state
from review import progress_log

NOTE_MAX = 80


def note_of(p):
    """One line (newlines and runs of spaces become one space), cut to NOTE_MAX characters."""
    return " ".join((p.get("note") or "").split())[:NOTE_MAX]


def state_of(p):
    state = p.get("state")
    if not isinstance(state, str):
        raise ValueError("state 要是文字（清掉就給空字串）")
    return state.strip()


def store_log(ticket, log):
    """Written as a history from now on; a batch-S2 `progress` goes with the first write."""
    ticket["progressLog"] = log
    ticket.pop("progress", None)


def ticket_progress(store, p):
    """Add an entry. `state`: one of config progressStates, or "" to clear (the note goes with it).
    The same as the newest entry is not added again."""
    key = known_key(store, p.get("key"))
    state = state_of(p)
    if state and state not in store.config["progressStates"]:
        raise ValueError(f"「{state}」不在設定頁的執行狀態清單裡")
    note = note_of(p) if state else ""
    ticket = store.tickets[key]
    log = [dict(e) for e in progress_log(ticket)]
    if not state and (not log or not log[-1]["state"]):
        raise ValueError("現在沒有執行狀態，不用清掉")
    if log and (log[-1]["state"], log[-1].get("note", "")) == (state, note):
        raise ValueError("跟最新一筆一樣，沒有另存")
    store_log(ticket, log + [{"state": state, "note": note, "at": time.time()}])
    return panel_state(store, p)


def picked(store, p):
    """(ticket, its history, which entry): `index` in the history and that entry's `at`, both as the
    panel last saw them, so an entry changed or removed meanwhile (another window) is never taken
    for another."""
    key = known_key(store, p.get("key"))
    index, at = p.get("index"), p.get("at")
    if not isinstance(index, int) or isinstance(index, bool):
        raise ValueError("index 要是整數")
    if not isinstance(at, (int, float)) or isinstance(at, bool) or not math.isfinite(at):
        raise ValueError("at 要是數字")
    ticket = store.tickets[key]
    log = [dict(e) for e in progress_log(ticket)]
    if not 0 <= index < len(log) or log[index]["at"] != at:
        raise ValueError("找不到這一筆執行狀態（可能剛在別的視窗改過或刪掉），重新整理後再試")
    return ticket, log, index


def progress_update(store, p):
    """Change an entry's state and line. It keeps its `at`; `editedAt` says when it was last changed.
    A state other than its own must be on the list; its own may have been taken off since. A clear
    has nothing to change."""
    ticket, log, index = picked(store, p)
    entry = log[index]
    if not entry["state"]:
        raise ValueError("清掉的那一筆不能改，只能刪")
    state = state_of(p)
    if not state:
        raise ValueError("要選一個狀態（要清掉請用「清掉」）")
    if state != entry["state"] and state not in store.config["progressStates"]:
        raise ValueError(f"「{state}」不在設定頁的執行狀態清單裡")
    note = note_of(p)
    if (state, note) == (entry["state"], entry.get("note", "")):
        raise ValueError("沒有改變")
    log[index] = {**entry, "state": state, "note": note, "editedAt": time.time()}
    store_log(ticket, log)
    return panel_state(store, p)


def progress_remove(store, p):
    """Take one entry out of the history; the one before it becomes the newest."""
    ticket, log, index = picked(store, p)
    del log[index]
    store_log(ticket, log)
    return panel_state(store, p)
