// What Cubi gives the panel, in a browser: `webkit.messageHandlers.cubi.postMessage` sends the
// call to serve.py and answers `{ok, out, err}` as Cubi does. serve.py puts this in first.
(function () {
  "use strict";
  // The token comes in the fragment (never sent to a server), is kept for this tab only, and
  // leaves the address bar at once.
  var m = /^#t=([A-Za-z0-9_-]+)$/.exec(location.hash);
  if (m) {
    sessionStorage.setItem("sprint-token", m[1]);
    history.replaceState(null, "", location.pathname);
  }
  var token = sessionStorage.getItem("sprint-token") || "";
  // Cubi's built-ins: answered here, never sent. The panel shows a command to paste instead of
  // asking for session.new (cubiHost.sessionNew false).
  var needsCubi = { "session.new": "開 Claude Code session 需要 Cubi" };
  window.cubiHost = { sessionNew: false, calendar: false };
  // A tab is done when Sprint was opened again (its Dock icon opens a newer tab, the one in use) or
  // when its server has ended (Sprint quit). It tries to close and otherwise sends nothing more, so
  // two tabs never change the data at once. The page shows `moved` (event "sprintmoved") and stops
  // its timers.
  var moved = "";
  var tabs = new BroadcastChannel("sprint-tabs");
  var beat = null;
  function end(text) {
    if (moved) return;
    moved = text;
    tabs.close();
    clearInterval(beat);
    window.close();
    window.dispatchEvent(new CustomEvent("sprintmoved", { detail: moved }));
  }
  var me = { born: performance.timeOrigin, id: Math.random() };
  var newer = function (m) { return m.born > me.born || (m.born === me.born && m.id > me.id); };
  tabs.onmessage = function (e) {
    if (e.data && newer(e.data)) end("已在新分頁開啟，可以關掉這一頁");
  };
  tabs.postMessage(me);
  // The server has ended when it cannot be reached at all, PING_MISSES times in a row; any answer,
  // whatever its status, means it is there, and a slow one only waits. Misses count only once a ping
  // has got through: where something blocks /ping from the start, the tab just stays, as before.
  var PING_EVERY = 2000, PING_MISSES = 3;
  var reached = false, misses = 0, waiting = false;
  beat = setInterval(function () {
    if (waiting || moved) return;
    waiting = true;
    fetch("/ping", { cache: "no-store" }).then(function () {
      waiting = false;
      reached = true;
      misses = 0;
    }, function () {
      waiting = false;
      if (reached && ++misses >= PING_MISSES) end("Sprint 已結束，可以關掉這一頁");
    });
  }, PING_EVERY);
  function postMessage(body) {
    if (moved) return Promise.resolve({ ok: false, out: "", err: moved });
    if (needsCubi[body.action]) return Promise.resolve({ ok: false, out: "", err: needsCubi[body.action] });
    return fetch("/call", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Sprint-Token": token },
      body: JSON.stringify({ action: body.action, args: body.args || [] })
    }).then(function (r) {
      if (r.status === 403) return { ok: false, out: "", err: "這個分頁的連線資訊失效了，請開 serve.py 印出的網址" };
      if (!r.ok) return r.text().then(function (t) { return { ok: false, out: "", err: "伺服器拒絕（" + r.status + "）：" + t }; });
      return r.json();
    }, function () {
      return { ok: false, out: "", err: "連不上本機伺服器：serve.py 已經停了嗎？" };
    });
  }
  window.webkit = { messageHandlers: { cubi: { postMessage: postMessage } } };
  // Links out (Jira) open in a new tab, so the panel stays.
  document.addEventListener("click", function (e) {
    var a = e.target.closest ? e.target.closest("a[href]") : null;
    if (a && a.origin !== location.origin) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
  }, true);
})();
