"""The browser version's stand-in for Cubi's built-in session.new: the command a person pastes into
a terminal to open the same restricted Claude Code session Cubi would open (Cubi's sources:
SessionLaunch.command, ClaudeHookInstaller.restrictedSettings, HookSetup.writeRestrictedSettings).
The only command the session may run is the handback script, at a path an allow rule can name as
it is; it hands the answer to sprint.py as `cubi --tool-run sprint <action>` does under Cubi.

Used only when handback.in_browser(): under Cubi none of this runs."""
import hashlib
import json
import os
import re

from handback import handback_path
from panel import check_code_dir

TOOLS = "Read,Grep,Glob,Bash"
# The tools whose rules are paths (as opposed to commands or domains).
PATH_TOOLS = {"Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Glob", "Grep"}
PLAIN = re.compile(r"[A-Za-z0-9/._-]+")


def is_plain_path(path):
    return path.startswith("/") and bool(PLAIN.fullmatch(path))


def allow_rule(handback, action):
    """The rule that lets the session run `<handback> <action> …` and nothing else (a `&&`, `;`,
    `|`, a new line, `$(…)` or a redirection makes the whole line refused: tried against Claude
    Code 2.1.332). None for anything that would need quoting."""
    if not is_plain_path(handback) or not PLAIN.fullmatch(action or "") or "/" in action:
        return None
    return f"Bash({handback} {action}:*)"


def portable_deny_rule(rule, anchor):
    """A deny rule as it must be written in another settings file to mean the same thing: in a path
    rule a single leading slash counts from the file it sits in, so it is written from `anchor`;
    everything else stays as written."""
    if not rule.endswith(")") or "(" not in rule:
        return rule
    tool, spec = rule[:rule.index("(")], rule[rule.index("(") + 1:-1]
    if tool not in PATH_TOOLS or not spec.startswith("/") or spec.startswith("//"):
        return rule
    return f"{tool}({anchor}{spec})"


def local_settings_directory(directory, home, exists=os.path.exists):
    """Where Claude Code reads .claude/settings.local.json from: the nearest folder upwards with a
    .git, never the home directory or the root; else the directory itself."""
    d = directory
    while d not in ("/", home, ""):
        if exists(d + "/.git"):
            return d
        d = os.path.dirname(d)
    return directory


def restricted_settings(layers):
    """Every layer's permissions.deny, in order, each rule once and rewritten for its anchor;
    nothing else of those files. Always: the auto and bypass modes off, reads kept inside the
    working directories. `layers`: (settings, anchor) pairs."""
    permissions = {"disableAutoMode": "disable", "disableBypassPermissionsMode": "disable",
                   "blockReadsOutsideWorkingDirectories": True}
    deny = []
    for settings, anchor in layers:
        rules = ((settings.get("permissions") if isinstance(settings, dict) else None) or {})
        rules = rules.get("deny") if isinstance(rules, dict) else None
        for rule in rules if isinstance(rules, list) else []:
            carried = portable_deny_rule(rule, anchor) if isinstance(rule, str) else rule
            if carried not in deny:
                deny.append(carried)
    if deny:
        permissions["deny"] = deny
    return {"permissions": permissions}


def read_settings(path):
    """Absent or blank: empty. Anything else must be a JSON object, or no session is opened."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return {}
    if not raw.strip():
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        raise ValueError(f"讀不懂 {path}（不是 JSON 物件），沒辦法帶上裡面的禁止規則，所以不開 session")
    return value


def write_settings(data_dir, directory):
    """The session's --settings, in sprint's data folder, one file per working directory (a command
    shown earlier for another folder keeps its own rules)."""
    home = os.path.expanduser("~")
    local = local_settings_directory(directory, home)
    settings = restricted_settings([
        (read_settings(os.path.join(home, ".claude", "settings.json")), "~/.claude"),
        (read_settings(os.path.join(directory, ".claude", "settings.json")), "/" + directory),
        (read_settings(os.path.join(local, ".claude", "settings.local.json")), "/" + directory),
    ])
    path = os.path.join(data_dir, f"restricted-settings-{hashlib.sha1(directory.encode()).hexdigest()[:12]}.json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(path + ".tmp", path)
    return path


def quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def plain_command(directory, prompt):
    """The line to paste for an ordinary session (jira.brief): Cubi's SessionLaunch.command with no
    restricted part, word for word. No flags: the session is the user's own, as typed in a terminal."""
    return " ".join(["cd", quote(directory), "&&", "claude", "--", quote(prompt)])


def command(data_dir, directory, prompt, read_dirs, actions):
    """The line to paste: Cubi's restricted session, word for word, with the handback script in the
    allow rules. Refused (ValueError) rather than handed out when it could not hold."""
    handback = handback_path()
    if not is_plain_path(handback):
        raise ValueError(f"寫回用的小腳本路徑有空白或特殊字元（{handback}），受限模式沒辦法只放行它，所以不給指令")
    if not (os.path.isfile(handback) and os.access(handback, os.X_OK)):
        raise ValueError(f"找不到寫回用的小腳本 {handback}，請重新執行安裝")
    rules = [allow_rule(handback, a) for a in actions]
    if None in rules:
        raise ValueError(f"動作名稱有英數、.、_、- 以外的字元，受限模式沒辦法只放行它：{'、'.join(actions)}")
    for folder in [directory] + list(read_dirs):
        check_code_dir(folder, "Claude Code session ")
    # Test or moved data (serve.py started with CUBI_SPRINT_DIR): the session, and the handback it
    # runs, get it too, or the answer would go to the default folder and never reach this panel.
    data_env = [f"CUBI_SPRINT_DIR={quote(os.environ['CUBI_SPRINT_DIR'])}"] if os.environ.get("CUBI_SPRINT_DIR") else []
    parts = ["cd", quote(directory), "&&"] + data_env + ["claude", "--restricted", "--permission-mode", "dontAsk", "--strict-mcp-config",
             "--disable-slash-commands", "--tools", quote(TOOLS), "--settings", quote(write_settings(data_dir, directory))]
    for folder in read_dirs:
        parts += ["--add-dir", quote(folder)]
    parts += ["--allowedTools"] + [quote(r) for r in rules] + ["--", quote(prompt)]
    return " ".join(parts)
