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
  // Opening Sprint again (its Dock icon) opens another tab on the same server. The newest tab is the
  // one in use: an older one hears it, tries to close, and otherwise sends nothing more, so two tabs
  // never change the data at once. The page shows `moved` (event "sprintmoved") and stops its timers.
  var moved = "";
  var me = { born: performance.timeOrigin, id: Math.random() };
  var newer = function (m) { return m.born > me.born || (m.born === me.born && m.id > me.id); };
  var tabs = new BroadcastChannel("sprint-tabs");
  tabs.onmessage = function (e) {
    if (moved || !e.data || !newer(e.data)) return;
    moved = "已在新分頁開啟，可以關掉這一頁";
    tabs.close();
    window.close();
    window.dispatchEvent(new CustomEvent("sprintmoved", { detail: moved }));
  };
  tabs.postMessage(me);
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
