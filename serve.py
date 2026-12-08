"""The sprint panel in a browser, without Cubi: a server on 127.0.0.1 that hands the page the
commands manifest.json lists, run the way Cubi runs them (ToolBridge / ToolRunner / ToolPlugin in
Cubi's sources): no shell, in this folder, the one text argument on stdin.

Only this machine, and only the page it served: a random port, a random token the page gets in the
URL's fragment (never sent to a server, never in a Referer) and sends back in a header; the Host
must be ours (DNS rebinding) and so must the Origin of every call (other sites' pages). Nothing
but the manifest's commands runs: none of Cubi's built-ins (session.new and the like).

    /usr/bin/python3 serve.py            opens the panel in the default browser
    /usr/bin/python3 serve.py --no-open  prints the address only
    (the Sprint app starts it through bin/sprint-app, with --owner)
"""
import argparse
import hmac
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# Run as /usr/bin/python3 -I serve.py, its own folder is not on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticker  # noqa: E402

HERE = Path(__file__).resolve().parent
# Cubi's limits (ToolPlugin.textLimit, ToolRunner.outputLimit).
TEXT_LIMIT = 262_144
OUTPUT_LIMIT = 4 << 20
# The largest call body a text at the limit can make: JSON may spell a character as \u0000.
BODY_LIMIT = 6 * TEXT_LIMIT + 4096
STATIC = {"/cubi-kit.js": "cubi-kit.js", "/bridge.js": "bridge.js"}
# A connection that stops sending (half a request, a body shorter than it said) is dropped after
# this long instead of holding its thread for good.
IDLE_TIMEOUT = 30
# Python turns a long run of digits into a number in quadratic time, holding every thread: none
# of sprint's calls has a number anywhere near this long.
NUMBER_DIGITS = 32


def number(kind):
    def parse(text):
        if len(text) > NUMBER_DIGITS:
            raise ValueError("number too long")
        return kind(text)
    return parse


def load_commands(folder):
    """The manifest's commands, `$plugin` resolved. Only text arguments: the only kind sprint
    uses, and the only kind checked here, so a manifest with another kind is refused at start."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    commands = {}
    for action, spec in manifest["commands"].items():
        if any(kind != "text" for kind in spec["args"]):
            raise ValueError(f"{action}: only text arguments are served")
        commands[action] = {"run": [str(folder) if w == "$plugin" else w.replace("$plugin/", f"{folder}/")
                                    for w in spec["run"]],
                            "args": len(spec["args"]), "stdin": spec.get("stdin"), "reveal": spec.get("reveal", False)}
    return commands


def show_in_finder(path):
    # An absolute path: it cannot be taken for one of open's options.
    subprocess.run(["/usr/bin/open", "-R", path], check=False)


def _drain(pipe, limit, into, kill):
    """Read `pipe` to its end, keeping at most `limit` bytes. Past it: True in `into[1]` and the
    command killed at once, which ends the other pipe too."""
    while True:
        chunk = pipe.read1(65536)
        if not chunk:
            return
        room = limit - len(into[0])
        into[0] += chunk[:max(room, 0)]
        if len(chunk) > room:
            into[1] = True
            kill()
            return


def run(command, args, folder, reveal=show_in_finder):
    """As Cubi's ToolRunner: `$N` words take argument N, `stdin` names the argument fed on stdin,
    no shell, in the plugin's folder, without CUBI_BIN (there is no cubi here) and with SPRINT_HOST. Past the output
    limit the command is killed, not read to its end. `reveal`: the output names a file to show in
    Finder; only an absolute path to an existing file is shown."""
    argv = [args[int(w[1:]) - 1] if re.fullmatch(r"\$\d+", w) else w for w in command["run"]]
    stdin = args[command["stdin"] - 1].encode() if command["stdin"] else b""
    # SPRINT_HOST tells sprint it runs here: a restricted session is a command to paste (launch.py).
    env = {k: v for k, v in os.environ.items() if k != "CUBI_BIN"} | {"SPRINT_HOST": "browser"}
    p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         cwd=folder, env=env, start_new_session=True)
    out, err = [b"", False], [b"", False]

    def kill():
        # Its own process group (start_new_session): whatever it started goes too.
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    readers = [threading.Thread(target=_drain, args=(p.stdout, OUTPUT_LIMIT, out, kill)),
               threading.Thread(target=_drain, args=(p.stderr, OUTPUT_LIMIT, err, kill))]
    for t in readers:
        t.start()
    try:
        p.stdin.write(stdin)
        p.stdin.close()
    except BrokenPipeError:
        pass   # it did not read it all (or was killed); its answer says why
    for t in readers:
        t.join()
    p.wait()
    p.stdout.close()
    p.stderr.close()
    if out[1] or err[1]:
        return {"ok": False, "out": "", "err": f"輸出超過 {OUTPUT_LIMIT >> 20} MB，已強制結束"}
    text, problem = out[0].decode("utf-8", "replace"), err[0].decode("utf-8", "replace")
    if command["reveal"]:
        path = text.strip()
        shown = path.startswith("/") and os.path.isfile(path)
        if shown:
            reveal(path)
        return {"ok": shown, "out": path, "err": problem}
    return {"ok": p.returncode == 0, "out": text, "err": problem}


def check_call(body, commands):
    """The action and its arguments, or why not (Cubi's wording where Cubi has one)."""
    action, args = body.get("action"), body.get("args")
    if not isinstance(action, str) or action not in commands:
        return None, f"不認得的動作：{action if isinstance(action, str) else '?'}"
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return None, "args 要是字串陣列"
    if len(args) != commands[action]["args"]:
        return None, f"參數要 {commands[action]['args']} 個，收到 {len(args)} 個"
    try:
        sizes = [len(a.encode("utf-8")) for a in args]
    except UnicodeEncodeError:
        return None, "內容不是合法的文字"
    if any(size > TEXT_LIMIT for size in sizes):
        return None, f"內容超過 {TEXT_LIMIT // 1024} KB"
    return (action, args), None


def page(folder, nonce):
    """index.html with the kit and the bridge first in <head> (Cubi puts its kit in at document
    start), and the nonce on its one inline script, the only one the policy lets run."""
    html = (folder / "index.html").read_text(encoding="utf-8")
    head = '<head>\n<script src="/cubi-kit.js"></script>\n<script src="/bridge.js"></script>'
    if html.count("<head>") != 1 or html.count("<script>") != 1:
        raise ValueError("index.html needs exactly one <head> and one inline <script>")
    return html.replace("<head>", head, 1).replace("<script>", f'<script nonce="{nonce}">', 1)


def one(headers, name):
    """The header's value when it is there exactly once, else None."""
    values = headers.get_all(name) or []
    return values[0] if len(values) == 1 else None


def handler(folder, commands, token, reveal=show_in_finder):
    token_bytes = token.encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "sprint"
        sys_version = ""
        timeout = IDLE_TIMEOUT

        def target(self):
            """The path as the request line has it: http.server turns a leading `//` into `/`."""
            words = self.requestline.split(" ")
            return words[1] if len(words) == 3 else ""

        def ours(self):
            """Our Host, said once, and a path (not an absolute-form target)."""
            host = f"127.0.0.1:{self.server.server_address[1]}"
            return one(self.headers, "Host") == host and self.target().startswith("/"), f"http://{host}"

        def send(self, code, body, kind, nonce=None):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            script = f"'self' 'nonce-{nonce}'" if nonce else "'self'"
            self.send_header("Content-Security-Policy", f"default-src 'none'; script-src {script}; style-src 'self' 'unsafe-inline'; "
                             "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def refuse(self, code, text):
            self.send(code, text.encode(), "text/plain; charset=utf-8")

        def do_GET(self):
            host_ok, _ = self.ours()
            if not host_ok:
                return self.refuse(403, "wrong host")
            path = self.target()
            if path == "/":
                nonce = secrets.token_urlsafe(16)
                return self.send(200, page(folder, nonce).encode(), "text/html; charset=utf-8", nonce)
            if path in STATIC:
                return self.send(200, (HERE / STATIC[path]).read_bytes(), "text/javascript; charset=utf-8")
            # The page asks this every few seconds: any answer means the server is still here
            # (bridge.js). Nothing in it, nothing done, so no token: what it tells, GET / tells too.
            if path == "/ping":
                return self.send(204, b"", "text/plain; charset=utf-8")
            self.refuse(404, "not found")

        def do_POST(self):
            host_ok, origin = self.ours()
            if not host_ok:
                return self.refuse(403, "wrong host")
            if one(self.headers, "Origin") != origin:
                return self.refuse(403, "wrong origin")
            if self.target() != "/call":
                return self.refuse(404, "not found")
            # Bytes: compare_digest refuses a str with anything but ASCII in it. Headers arrive
            # as Latin-1, so every one encodes.
            given = (one(self.headers, "X-Sprint-Token") or "").encode("latin-1", "replace")
            if not hmac.compare_digest(given, token_bytes):
                return self.refuse(403, "wrong token")
            if one(self.headers, "Content-Type") is None or self.headers.get_content_type() != "application/json":
                return self.refuse(415, "json only")
            if self.headers.get("Transfer-Encoding") is not None:
                return self.refuse(411, "length required")
            length = one(self.headers, "Content-Length")
            if length is None or not re.fullmatch(r"[0-9]+", length):
                return self.refuse(411, "length required")
            if int(length) > BODY_LIMIT:
                return self.refuse(413, "too large")
            try:
                raw = self.rfile.read(int(length))
            except OSError:   # timed out: a body shorter than it said
                self.close_connection = True
                return
            try:
                body = json.loads(raw, parse_int=number(int), parse_float=number(float))
            except (ValueError, RecursionError):
                return self.refuse(400, "not json")
            if not isinstance(body, dict):
                return self.refuse(400, "not an object")
            call, why = check_call(body, commands)
            if not call:
                return self.refuse(400, why)
            reply = run(commands[call[0]], call[1], folder, reveal)
            self.send(200, json.dumps(reply, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def log_message(self, fmt, *args):
            pass

    return Handler


def serve(port=0, folder=HERE, reveal=show_in_finder):
    commands = load_commands(folder)
    token = secrets.token_urlsafe(32)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler(folder, commands, token, reveal))
    return server, token


def main():
    parser = argparse.ArgumentParser(description="The sprint panel in a browser, on this Mac only.")
    parser.add_argument("--no-open", action="store_true", help="print the address, do not open a browser")
    parser.add_argument("--no-tick", action="store_true", help="do not run sprint's minute tick (tests)")
    parser.add_argument("--owner", type=int, help="stop when this process ends (the Sprint app, bin/sprint-app)")
    opts = parser.parse_args()
    lock = ticker.hold_lock(ticker.data_dir())
    if lock is None:
        sys.exit("sprint 面板已經開著了：同一份資料只能開一個（Sprint app 或另一個終端機視窗）")
    server, token = serve()
    if opts.owner is not None:
        try:
            ticker.watch_owner(opts.owner, server.shutdown)
        except ValueError as e:
            sys.exit(f"--owner：{e}")
    tick = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))["tick"]
    commands = load_commands(HERE)
    stop_ticks = ticker.start(lambda arg: run(commands[tick["action"]], [arg], HERE), tick["every"]) if not opts.no_tick else None
    url = f"http://127.0.0.1:{server.server_address[1]}/#t={token}"
    print(f"sprint 面板：{url}\n關掉這個視窗或按 Ctrl-C 就停止。", flush=True)
    if not opts.no_open:
        subprocess.run(["/usr/bin/open", url], check=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    if stop_ticks:
        stop_ticks.set()
    server.server_close()


if __name__ == "__main__":
    sys.exit(main())
