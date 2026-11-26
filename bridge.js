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
  // Cubi's built-ins, and what needs one to be any use: answered here, never sent.
  var needsCubi = {
    "session.new": "開 Claude Code session 需要 Cubi",
    "estimate.brief": "瀏覽器版還不能開 AI 估點，請用 Cubi 開這個面板",
    "review.brief": "瀏覽器版還不能用 Claude 整理，請用 Cubi 開這個面板"
  };
  window.cubiHost = { sessionNew: false, calendar: false };
  function postMessage(body) {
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
