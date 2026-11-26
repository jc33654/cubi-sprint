"""Cubi's minute tick (manifest `tick`), for the browser version: while serve.py runs, sprint's own
tick every minute (a waiting sprint starts, timers of sessions gone are stopped, hours waiting
for Jira are written), with no sessions (only Cubi knows them) and the calendar entries dropped
(only Cubi writes the calendar).

Not while Cubi runs: Cubi ticks then, with the sessions it sees; a tick from here without them
could stop a timer of a session only Cubi reports. One tick at a time: the next starts a minute
after the last one ended.

And how long the server lives: one per data folder (a lock), and, started by the Sprint app, no
longer than the app."""
import fcntl
import json
import os
import select
import subprocess
import sys
import threading
from pathlib import Path

# store.DEFAULT_DIR (tests/test_app.py holds them equal): the server does not load sprint's modules.
DATA_DIR = "~/Library/Application Support/cubi/sprint"


def data_dir():
    return Path(os.environ.get("CUBI_SPRINT_DIR") or DATA_DIR).expanduser()


def hold_lock(folder):
    """The open lock file while no other server uses this data folder, else None. Held until the
    process ends: the file stays open with it."""
    folder.mkdir(parents=True, exist_ok=True)
    f = open(folder / ".serve.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def process_uid(pid):
    """The user process `pid` runs as, or None when there is no such process."""
    out = subprocess.run(["/bin/ps", "-o", "uid=", "-p", str(pid)], capture_output=True, text=True)
    return int(out.stdout) if out.returncode == 0 else None


def watch_owner(pid, on_gone):
    """Calls `on_gone` (in a thread of its own) when process `pid`, the app that started the
    server, has ended: quit, crashed or killed. The kernel says so (kqueue NOTE_EXIT), for that
    very process: a later process given the same pid is not it. A ValueError when `pid` is not a
    process of this user, or has ended already."""
    uid = process_uid(pid)
    if uid is None:
        raise ValueError(f"{pid} 已經結束了")
    if uid != os.getuid():
        raise ValueError(f"{pid} 不是這個使用者的行程")
    kq = select.kqueue()
    try:
        kq.control([select.kevent(pid, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_ONESHOT, select.KQ_NOTE_EXIT)], 0)
    except ProcessLookupError:
        kq.close()
        raise ValueError(f"{pid} 已經結束了") from None

    def wait():
        kq.control(None, 1)
        kq.close()
        on_gone()

    threading.Thread(target=wait, daemon=True, name="sprint-owner").start()


def cubi_running():
    """A process of this user named exactly `cubi` (Cubi.app's executable, or one built from source)."""
    return subprocess.run(["/usr/bin/pgrep", "-U", str(os.getuid()), "-x", "cubi"], capture_output=True).returncode == 0


def tick_once(run_tick, cubi=cubi_running):
    """One tick unless Cubi runs. What happened, in a word, for the log: never the output."""
    if cubi():
        return "cubi"
    result = run_tick(json.dumps({"sessions": []}))
    return "ok" if result["ok"] else "failed"


def start(run_tick, every, cubi=cubi_running, log=lambda line: print(line, file=sys.stderr, flush=True)):
    """Ticks now and then `every` seconds after each one ends, in a thread of its own, until the
    returned event is set. A failed or crashed tick is said once in the log and the next one comes
    as usual; while Cubi runs, that is said once too."""
    stop = threading.Event()

    def loop():
        last = None
        while not stop.is_set():
            try:
                outcome = tick_once(run_tick, cubi)
            except Exception as e:  # noqa: BLE001 — one bad minute must not end the ticks for good
                outcome = f"crashed ({type(e).__name__})"
            if outcome != last and outcome != "ok":
                log({"cubi": "sprint 的例行工作交給 Cubi（Cubi 在跑；Cubi 裡的 sprint 要開著）",
                     "failed": "sprint 的例行工作這一分鐘失敗了，下一分鐘再試"}.get(outcome, f"sprint 的例行工作出錯：{outcome}，下一分鐘再試"))
            last = outcome
            stop.wait(every)

    threading.Thread(target=loop, daemon=True, name="sprint-tick").start()
    return stop
