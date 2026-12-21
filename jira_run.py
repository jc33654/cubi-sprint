"""Run the user's own /jira on one ticket: an ordinary Claude Code session, with all of the user's
permissions, tools and MCP servers, opened in the folder set in 設定 with "/jira KEY" as its first
line. Only the key goes into that line: nothing Jira or this panel holds about the ticket. The
session starts in the user's own default permission mode; nothing here sets or changes it."""
import os

from common import known_key
from handback import in_browser
from launch import plain_command
from panel import check_code_dir


def jira_brief(store, p):
    """Where to open the session and its first line; the panel then asks cubi (built-in
    session.new, restricted: false) to open it, after cubi's own confirmation. In the browser
    version, also the command to paste. Writes nothing."""
    key = known_key(store, p.get("key"))
    raw = str(store.config.get("jiraSessionDir") or "").strip()
    if not raw:
        raise ValueError("先在設定頁填 /jira 要開在哪個資料夾（設定分頁「執行 /jira」）")
    # Checked again here, not only when saved: config.json may have been edited by hand.
    check_code_dir(raw, "/jira session ")
    directory = os.path.expanduser(raw)
    out = {"directory": directory, "prompt": f"/jira {key}"}
    if in_browser():
        out["command"] = plain_command(directory, out["prompt"])
    return out
