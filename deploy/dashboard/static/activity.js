// The Activity page's live events: asks for new ones every 3 seconds and adds them at the top (no page reload).
// A separate file because the dashboard's security rules don't run scripts written inside a page.
(function () {
  var box = document.getElementById("activity-lines");
  var state = document.getElementById("activity-live");
  if (!box || !state) return;
  var url = box.getAttribute("data-url");
  var after = parseInt(box.getAttribute("data-after") || "0", 10);
  var MAX = 400, busy = false, stopped = false, timer = null;

  function say(text, cls) {
    state.className = "small live " + (cls || "muted");
    state.textContent = "";
    if (!cls || cls === "muted") { var sp = document.createElement("span"); sp.className = "spin"; state.appendChild(sp); }
    state.appendChild(document.createTextNode(text));
  }
  function ago(at) {
    if (!at) return "";
    var d = Math.max(0, Date.now() / 1000 - at);
    if (d < 60) return "just now";
    if (d < 3600) return Math.floor(d / 60) + " min ago";
    if (d < 86400) return Math.floor(d / 3600) + " h ago";
    if (d < 172800) return "yesterday";
    return Math.floor(d / 86400) + " days ago";
  }
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }

  function card(ev, fresh) {                         // text only: nothing from the log is ever read as HTML
    var row = el("div", "ev k-" + ev.kind + (fresh ? " new" : ""));
    row.appendChild(el("span", "ic", ev.icon));
    var mid = el("div");
    mid.appendChild(el("div", "t", ev.title));
    var det = el("details", "toggle"), sm = el("summary");
    sm.appendChild(el("span", "s", "Show details")); sm.appendChild(el("span", "h", "Hide details")); det.appendChild(sm); det.appendChild(el("div", "raw", ev.raw));
    mid.appendChild(det);
    row.appendChild(mid);
    var w = el("span", "when", ago(ev.at)); w.setAttribute("data-at", ev.at || "");
    if (ev.at) w.title = new Date(ev.at * 1000).toLocaleString();
    row.appendChild(w);
    return row;
  }
  function add(events, reset) {
    if (reset) box.textContent = "";
    var frag = document.createDocumentFragment();
    for (var i = 0; i < events.length; i++) frag.appendChild(card(events[i], !reset));
    box.insertBefore(frag, box.firstChild);
    while (box.childNodes.length > MAX) box.removeChild(box.lastChild);
    var empty = document.getElementById("activity-empty");
    if (empty && box.childNodes.length) empty.style.display = "none";
  }
  function refreshTimes() {
    var ws = box.querySelectorAll(".when[data-at]");
    for (var i = 0; i < ws.length; i++) { var at = parseFloat(ws[i].getAttribute("data-at")); if (at) ws[i].textContent = ago(at); }
  }

  function tick() {
    if (stopped || busy || document.hidden) return;
    busy = true;
    fetch(url + (url.indexOf("?") < 0 ? "?" : "&") + "after=" + after, {credentials: "same-origin", cache: "no-store"})
      .then(function (r) {
        var type = r.headers.get("Content-Type") || "";
        if (!r.ok || type.indexOf("application/json") < 0) throw new Error(r.status === 403 ? "no access" : "signed out");
        return r.json();
      })
      .then(function (d) {
        after = d.after;
        if (d.events.length || d.reset) add(d.events, d.reset);
        refreshTimes();
        say("Live", "live-on");
      })
      .catch(function (e) {
        if (e.message === "signed out" || e.message === "no access") {
          stopped = true; clearInterval(timer);
          say("Live updates stopped (" + e.message + "). Reload the page.", "warn");
        } else {
          say("Can't reach the server right now; trying again…", "warn");
        }
      })
      .then(function () { busy = false; });
  }

  timer = setInterval(tick, 3000);
  document.addEventListener("visibilitychange", tick);
  tick();
})();
