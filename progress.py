"""Where the user's own work on a ticket stands, beside Jira's status: one of the states listed in the
settings (等確認, code review…) and a line on it. Kept on this computer only; Jira never sees it."""
import time

from common import known_key
from panel import panel_state

NOTE_MAX = 80


def ticket_progress(store, p):
    """`state`: one of config progressStates, or "" to clear (the note goes with it). `note`: one line
    (newlines and runs of spaces become one space), cut to NOTE_MAX characters."""
    key = known_key(store, p.get("key"))
    state = p.get("state")
    if not isinstance(state, str):
        raise ValueError("state 要是文字（清掉就給空字串）")
    state = state.strip()
    ticket = store.tickets[key]
    if not state:
        ticket["progress"] = None
        return panel_state(store, p)
    if state not in store.config["progressStates"]:
        raise ValueError(f"「{state}」不在設定頁的執行狀態清單裡")
    note = " ".join((p.get("note") or "").split())[:NOTE_MAX]
    ticket["progress"] = {"state": state, "note": note, "at": time.time()}
    return panel_state(store, p)
