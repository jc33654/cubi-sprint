// Drives bridge.js (real file) with stubbed browser globals. Usage: jsc tests/bridge_harness.js -- <bridge.js> <scenario>
var src = readFile(arguments[0]), scenario = arguments[1];
var log = [], timers = [], fetches = [], channels = [];
var window = this;
var location = { hash: "#t=abc", pathname: "/" };
var sessionStorage = { s: {}, setItem: function (k, v) { this.s[k] = v; }, getItem: function (k) { return this.s[k] || null; } };
var history = { replaceState: function () {} };
var performance = { timeOrigin: 1000 };
var document = { addEventListener: function () {} };
function CustomEvent(t, o) { this.type = t; this.detail = o.detail; }
window.close = function () { log.push("close"); };
window.dispatchEvent = function (e) { log.push("event:" + e.detail); };
function BroadcastChannel(n) { this.closed = false; channels.push(this); }
BroadcastChannel.prototype.postMessage = function (m) { log.push("bc-post"); };
BroadcastChannel.prototype.close = function () { this.closed = true; log.push("bc-close"); };
var nextId = 1;
function setInterval(f, ms) { var id = nextId++; timers.push({ id: id, f: f, ms: ms, live: true }); return id; }
function clearInterval(id) { timers.forEach(function (t) { if (t.id === id) t.live = false; }); log.push("clear:" + id); }
function fetch(url, opts) {
  var d = {}; d.p = new Promise(function (res, rej) { d.res = res; d.rej = rej; }); d.url = url; fetches.push(d); return d.p;
}
function tick() { timers.forEach(function (t) { if (t.live) t.f(); }); drainMicrotasks(); }
function last() { return fetches[fetches.length - 1]; }
function ok(status) { last().res({ status: status || 204, ok: (status || 204) < 300 }); drainMicrotasks(); }
function fail() { last().rej(new TypeError("Failed to fetch")); drainMicrotasks(); }
eval(src);
drainMicrotasks();
var pings = function () { return fetches.filter(function (f) { return f.url === "/ping"; }).length; };
var ended = function () { return log.filter(function (l) { return l.indexOf("event:") === 0; }); };
var out = [];
function check(name, cond) { out.push((cond ? "PASS " : "FAIL ") + name); }
if (scenario === "blocked-from-start") {
  for (var i = 0; i < 10; i++) { tick(); fail(); }
  check("10 misses before any success: not ended", ended().length === 0);
} else if (scenario === "three-misses") {
  tick(); ok();
  tick(); fail(); tick(); fail();
  check("2 misses: not ended", ended().length === 0);
  tick(); fail();
  check("3rd miss: ended once with ended text", ended().length === 1 && ended()[0] === "event:Sprint 已結束，可以關掉這一頁");
  check("window.close called", log.indexOf("close") >= 0);
  var n = pings(); tick(); tick();
  check("no ping after end", pings() === n);
  var before = fetches.length;
  window.webkit.messageHandlers.cubi.postMessage({ action: "panel.state" }).then(function (r) { out.push("postMessage after end -> ok=" + r.ok + " err=" + r.err); });
  drainMicrotasks();
  check("no /call fetch after end", fetches.length === before);
} else if (scenario === "reset") {
  tick(); ok(); tick(); fail(); tick(); fail(); tick(); ok(); tick(); fail(); tick(); fail();
  check("success resets misses", ended().length === 0);
} else if (scenario === "http-error-alive") {
  tick(); ok(); tick(); fail(); tick(); fail(); tick(); ok(500); tick(); fail(); tick(); fail();
  check("HTTP 500 counts as alive", ended().length === 0);
  var n2 = pings(); tick(); check("polling continues after a 500", pings() === n2 + 1);
  tick(); fail(); tick(); fail(); tick(); fail(); check("then 3 misses still end", ended().length === 1);
} else if (scenario === "no-overlap") {
  tick(); var n0 = pings(); tick(); tick(); tick();
  check("pending ping: no new pings", pings() === n0 && n0 === 1);
  ok(); tick();
  check("after answer: next ping goes", pings() === 2);
} else if (scenario === "newer-tab") {
  tick(); ok();
  channels[0].onmessage({ data: { born: 2000, id: 0.5 } });
  check("newer tab: ended with moved text", ended().length === 1 && ended()[0] === "event:已在新分頁開啟，可以關掉這一頁");
  var n1 = pings(); tick(); tick();
  check("newer tab: polling stopped", pings() === n1);
  channels[0].onmessage({ data: { born: 3000, id: 0.5 } });
  check("end only once", ended().length === 1);
} else if (scenario === "older-tab") {
  channels[0].onmessage({ data: { born: 500, id: 0.5 } });
  check("older tab message ignored", ended().length === 0);
}
print(out.join("\n"));
