// The Activity tab's live log: asks for new lines every 3 seconds and adds them at the top (no page reload).
// A separate file because the dashboard's security rules don't run scripts written inside a page.
(function () {
  var box = document.getElementById("activity-lines");
  var state = document.getElementById("activity-live");
  if (!box || !state) return;
  var url = box.getAttribute("data-url");
  var after = parseInt(box.getAttribute("data-after") || "0", 10);
  var count = document.getElementById("activity-count");
  var MAX = 400, busy = false, stopped = false, timer = null;

  function shown() { return box.childNodes.length; }
  function say(text, cls) { state.textContent = text; state.className = "small " + (cls || "muted"); }

  function add(lines, reset) {
    if (reset) box.textContent = "";
    var frag = document.createDocumentFragment();
    for (var i = 0; i < lines.length; i++) {
      var row = document.createElement("div");
      row.textContent = lines[i];                       // text only: a line is never read as HTML
      if (!reset) row.className = "new";
      frag.appendChild(row);
    }
    box.insertBefore(frag, box.firstChild);
    while (shown() > MAX) box.removeChild(box.lastChild);
    var empty = document.getElementById("activity-empty");
    if (empty && shown()) empty.style.display = "none";
    if (count) count.textContent = shown() + " line(s)";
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
        if (d.lines.length || d.reset) add(d.lines, d.reset);
        say("● Live: new lines appear at the top", "live");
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
