"""Cubi's minute tick (manifest `tick`), for the browser version: while serve.py runs, sprint's own
tick every minute (a waiting sprint starts, timers of sessions gone are stopped, hours waiting
for Jira are written), with no sessions (only Cubi knows them) and the calendar entries dropped
(only Cubi writes the calendar).

Not while Cubi runs: Cubi ticks then, with the sessions it sees; a tick from here without them
could stop a timer of a session only Cubi reports. One tick at a time: the next starts a minute
after the last one ended."""
import json
import os
import subprocess
import sys
import threading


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
